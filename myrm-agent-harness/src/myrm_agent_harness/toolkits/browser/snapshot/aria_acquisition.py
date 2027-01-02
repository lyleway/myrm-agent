"""Page-level capture of the ARIA snapshot (Layer 1).

[INPUT]
- patchright.async_api::Page (POS: Patchright page instance; its `aria_snapshot(mode="ai")` is the one source of the tree and of every ref)
- toolkits.browser.exceptions::AriaAcquisitionError (POS: the page could not produce a snapshot)
- toolkits.browser.snapshot.aria_parser::parse_aria_text, iter_nodes, node_label (POS: line parser of the browser's ARIA text)
- toolkits.browser.snapshot.aria_enhancer::enhance_aria_tree (POS: scope filter, blocking marks, boxes)
- toolkits.browser.snapshot.aria_renderer::render_aria_text (POS: text renderer)
- toolkits.browser.snapshot.aria_roles::is_interactive (POS: node class)
- toolkits.browser.snapshot.aria_types::AriaNode, RefInfo, RefReach, ViewportMetrics, parse_ref (POS: pipeline data types and the ref grammar)
- toolkits.browser.snapshot.element_detectors::detect_blocking_modal, layer_refs, detect_hover_surfaces (POS: page-side detectors)
- toolkits.browser.utils.selectors::PASSWORD_FIELD_SELECTOR (POS: password fields)
- core.security.filled_secrets::get_filled_secrets (POS: the secret values a fill wrote into a context, masked by value)

[OUTPUT]
- PageCapture: the rendered snapshot, the refs it makes addressable, the refs an open layer covers, the document it describes
  and what the browser still resolves by ref afterwards
- capture_page_snapshot: the one page-level capture used by the agent snapshot, the navigation preview, the inspector view
  and the takeover trace
- restore_page_refs: a whole-page capture whose text is dropped, so the browser resolves the refs of the whole page again

[POS]
Layer 1 of the ARIA snapshot pipeline and its single entry point. One `aria_snapshot(mode="ai")` call returns the tree of
the page with every frame and open shadow root, each element carrying the browser's own reference; the capture parses it,
masks secrets, marks what an open layer covers and renders it. The refs are never derived here, so a ref means the same
element in every capture of the same document. The browser resolves a ref against its latest snapshot only, so a capture
of a region or of a page with an open layer leaves the refs outside it to `restore_page_refs`. The browser waits for
every iframe until the capture's deadline (`_SNAPSHOT_TIMEOUT_MS` unless the caller passes a shorter one), so an iframe
that stops answering holds a capture up for that long and is left out of its text; a capture that took long is logged
because the text alone does not show that an iframe is missing.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from myrm_agent_harness.core.security.filled_secrets import get_filled_secrets
from myrm_agent_harness.toolkits.browser.exceptions import AriaAcquisitionError
from myrm_agent_harness.toolkits.browser.utils.selectors import PASSWORD_FIELD_SELECTOR

from .aria_enhancer import enhance_aria_tree
from .aria_parser import iter_nodes, node_label, parse_aria_text
from .aria_renderer import render_aria_text
from .aria_roles import is_interactive
from .aria_types import AriaNode, RefInfo, RefReach, ViewportMetrics, parse_ref
from .element_detectors import BlockingLayer, detect_blocking_modal, detect_hover_surfaces, layer_refs

if TYPE_CHECKING:
    from patchright.async_api import Page

logger = logging.getLogger(__name__)

_SNAPSHOT_TIMEOUT_MS = 10_000
# From this long on a capture is logged: a page whose iframe stopped answering is returned only at its deadline and its
# text does not show that an iframe is missing, so the duration is the only sign of it. A capture whose caller set a
# deadline below this never reaches it.
_SLOW_CAPTURE_S = 5.0
_PROBE_TIMEOUT_MS = 1_000
_PASSWORD_MASK = '"[PASSWORD HIDDEN]"'


@dataclass(frozen=True, slots=True)
class PageCapture:
    """One capture: ``tree`` is what the model reads (``truncated`` when the token budget cut it), ``refs`` the
    elements it may address, ``blocked`` the interactive elements an open layer covers, ``document`` identifies the
    document so refs of an earlier one are not kept, ``reach`` what the browser resolves by ref once the capture is
    done (None: every ref of the document)."""

    tree: str
    refs: dict[str, RefInfo]
    blocked: dict[str, RefInfo]
    document: str
    truncated: bool
    reach: RefReach | None = None


async def _native_text(page: Page, selector: str, *, max_depth: int | None, include_bbox: bool, timeout_ms: int) -> str:
    """The browser's ARIA text of the page, or of the region ``selector`` names, ``max_depth`` levels below its root.

    The browser waits for every iframe until ``timeout_ms``, so an iframe that stops answering holds the capture up for
    the whole of it and is missing from the text; a capture that took ``_SLOW_CAPTURE_S`` or longer is logged.
    """
    started = time.monotonic()
    try:
        text = await page.locator(selector or ":root").aria_snapshot(
            mode="ai", boxes=include_bbox, depth=max_depth, timeout=timeout_ms
        )
    except Exception as exc:
        raise AriaAcquisitionError(
            f"Failed to acquire ARIA tree with selector '{selector or ':root'}'",
            context={"selector": selector},
            cause=exc,
        ) from exc
    elapsed = time.monotonic() - started
    if elapsed >= _SLOW_CAPTURE_S:
        logger.warning(
            "ARIA capture took %.1fs (limit %gs); an iframe that does not answer holds a capture up until the limit",
            elapsed,
            timeout_ms / 1000,
        )
    return text


async def _document_id(page: Page) -> str:
    """Identifies the current document: it changes on a navigation to a new document, not on in-page route changes."""
    try:
        return str(await page.evaluate("performance.timeOrigin"))
    except Exception:
        return page.url


async def _viewport(page: Page, include_bbox: bool) -> ViewportMetrics | None:
    if not include_bbox:
        return None
    try:
        scroll_x, scroll_y, width, height = await page.evaluate("[scrollX, scrollY, innerWidth, innerHeight]")
    except Exception:
        return None
    return ViewportMetrics(int(scroll_x), int(scroll_y), int(width), int(height))


async def _is_password_field(page: Page, ref: str) -> bool:
    """Whether the element is a password field; an element that cannot be inspected is treated as one."""
    try:
        return bool(
            await page.locator(f"aria-ref={ref}").evaluate(
                "(el, selector) => el.matches(selector)", PASSWORD_FIELD_SELECTOR, timeout=_PROBE_TIMEOUT_MS
            )
        )
    except Exception:
        return True


async def _mask_secrets(page: Page, nodes: Iterable[AriaNode]) -> None:
    """Replace every secret the page shows with a mask: the values of its password fields, and the values a fill wrote
    into its context, wherever they appear in frames and shadow roots too.

    The browser's text carries input values, passwords included. A password field is found by asking the browser about
    each textbox that holds a value, by the ref the browser gave it. A fill can write a secret into any field, and the
    page may repeat it as static text, so the values the fills wrote are masked by value in every element. The same
    text in another element, such as the revealed copy of a password field or a confirmation box, is the same secret.
    """
    every_node = list(nodes)
    holders = [node for node in every_node if node.role == "textbox" and node.ref and node.text_raw]
    verdicts = await asyncio.gather(*(_is_password_field(page, str(node.ref)) for node in holders))
    password_values = {
        node.text_raw for node, is_password in zip(holders, verdicts, strict=True) if is_password and node.text_raw
    }
    secrets = password_values | get_filled_secrets().values_in(page.context)
    for node in every_node:
        if node.text_raw in secrets:
            node.text_raw = _PASSWORD_MASK


async def _blocking_layer(page: Page) -> tuple[BlockingLayer | None, frozenset[str]]:
    """The open layer that covers the page and the refs of the elements inside it.

    Read next to the page's own capture instead of after it: the browser keeps a ref bound to its element across
    snapshots, so both reads agree and the layer adds no wall time to the capture. Either read may be the browser's
    latest, which is why a capture with an open layer only guarantees the refs inside the layer.
    """
    layer = await detect_blocking_modal(page)
    if layer is None:
        return None, frozenset()
    return layer, await layer_refs(page, layer)


def _top_frame(nodes: Iterable[AriaNode]) -> int | None:
    """Frame number of the tab's top frame: the first node of a capture is the page's document or an element of it."""
    root = next(iter_nodes(nodes), None)
    parsed = parse_ref(root.ref) if root is not None and root.ref else None
    return None if parsed is None else parsed[0]


def _blocked_refs(layer: BlockingLayer | None, inside: frozenset[str], nodes: list[AriaNode]) -> dict[str, RefInfo]:
    """The interactive elements outside an open layer, when that layer leaves something usable inside it."""
    if layer is None:
        return {}
    interactive = {
        node.ref: RefInfo(role=node.role, name=node_label(node))
        for node in iter_nodes(nodes)
        if node.ref and is_interactive(node.role, node.attrs)
    }
    if inside.isdisjoint(interactive):
        return {}
    return {ref: info for ref, info in interactive.items() if ref not in inside}


async def capture_page_snapshot(
    page: Page,
    *,
    scope: str = "content",
    compact: bool = False,
    selector: str = "",
    max_depth: int | None = None,
    include_bbox: bool = False,
    include_iframes: bool = True,
    max_tokens: int = 0,
    timeout_ms: int | None = None,
) -> PageCapture:
    """Capture the page (or the element ``selector`` names) as the snapshot the model reads.

    Args:
        page: The page to capture; frames and open shadow roots are part of its tree.
        scope: Which elements are addressable: interactive / content-only / content / full.
        compact: Leave out lines that carry no name, text or ref.
        selector: CSS selector of the region to capture; empty captures the whole page; when set, frames are left out.
        max_depth: Levels to keep below the root of the captured region (the document, or the element ``selector``
            names); 1 keeps only its direct children (None = unlimited).
        include_bbox: Measure addressable elements (page-absolute boxes and semantic positions).
        include_iframes: Keep the content of iframes.
        max_tokens: Token budget of the rendered text (0 = unlimited).
        timeout_ms: How long the browser may take (None = ``_SNAPSHOT_TIMEOUT_MS``); an iframe that has not answered by
            then is left out of the text, and a page whose own frame has not answered fails.

    Raises:
        ValueError: ``max_depth`` is below 1, or ``timeout_ms`` is not positive.
        AriaAcquisitionError: The page (or the region) produced no snapshot.
    """
    if max_depth is not None and max_depth < 1:
        raise ValueError(f"max_depth must be >= 1, got {max_depth}")
    deadline_ms = _SNAPSHOT_TIMEOUT_MS if timeout_ms is None else timeout_ms
    if deadline_ms < 1:
        raise ValueError(f"timeout_ms must be >= 1, got {timeout_ms}")
    text, (layer, inside), hover_surfaces, document, viewport = await asyncio.gather(
        _native_text(page, selector, max_depth=max_depth, include_bbox=include_bbox, timeout_ms=deadline_ms),
        _blocking_layer(page),
        detect_hover_surfaces(page),
        _document_id(page),
        _viewport(page, include_bbox),
    )
    nodes = parse_aria_text(text)
    if selector or not include_iframes:
        for node in iter_nodes(nodes):
            if node.role == "iframe":
                node.children.clear()
    await _mask_secrets(page, iter_nodes(nodes))
    blocked = _blocked_refs(layer, inside, nodes)
    enhanced, refs = enhance_aria_tree(
        nodes, scope=scope, blocked=blocked, hover_surfaces=hover_surfaces, viewport=viewport
    )
    tree, truncated = render_aria_text(enhanced, compact=compact, max_tokens=max_tokens)
    # The browser resolves a ref against its latest snapshot only: the region captured above, or the layer's own
    # snapshot (read beside the page's, either may finish last), covers just part of the page. A depth limit only
    # trims the text; the browser still knows every element below it.
    covered = frozenset(refs) if selector else None
    if layer is not None:
        covered = inside if covered is None else covered & inside
    reach = None if covered is None else RefReach(covered, _top_frame(nodes))
    return PageCapture(tree=tree, refs=refs, blocked=blocked, document=document, truncated=truncated, reach=reach)


async def restore_page_refs(page: Page) -> None:
    """Let the browser resolve the refs of the whole page again after a capture that covered only part of it.

    An element keeps its ref while its role and name stay the same, so a capture of the whole page, whose text is
    dropped, makes the refs of the untouched elements resolve again; a removed element stays unresolvable.

    Raises:
        AriaAcquisitionError: The page produced no snapshot.
    """
    await _native_text(page, "", max_depth=None, include_bbox=False, timeout_ms=_SNAPSHOT_TIMEOUT_MS)
