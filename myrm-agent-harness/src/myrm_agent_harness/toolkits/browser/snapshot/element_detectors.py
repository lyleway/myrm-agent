"""Page-side detectors that complete the browser's ARIA text.

[INPUT]
- snapshot.detector_scripts::MODAL_BLOCKING_SCRIPT, HOVER_SURFACE_SCRIPT (POS: the page-side detection scripts)

[OUTPUT]
- BlockingLayer: an open dialog or overlay that covers the page
- detect_blocking_modal: the layer that really covers the page, or None
- layer_refs: the refs of the elements inside a layer (the controls the layer leaves usable)
- detect_hover_surfaces: triggers whose sub-menus appear on hover

[POS]
Detection that the ARIA text alone cannot give. The layer is named by a script that checks it is drawn and either
declares itself modal or hides most of the controls outside it; the elements inside it are then read from the browser's
own ARIA text of that subtree, so "inside" means the same elements the refs name. Every detector is best-effort: a
failure means "nothing detected", never a failed snapshot.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from patchright.async_api import Page

logger = logging.getLogger(__name__)

_DETECT_TIMEOUT_S = 2.0
_REF_TOKEN_RE = re.compile(r"\[ref=([^\]]+)\]")


class BlockingLayer(TypedDict):
    """The layer the script found: its role, how much of the viewport it covers, and a selector for its element."""

    role: str
    coverage: float
    zIndex: int
    selector: str


async def detect_blocking_modal(page: Page) -> BlockingLayer | None:
    """The open dialog or overlay that really covers the page (drawn, and above other controls), or None."""
    from .detector_scripts import MODAL_BLOCKING_SCRIPT

    try:
        found = await asyncio.wait_for(page.evaluate(MODAL_BLOCKING_SCRIPT), timeout=_DETECT_TIMEOUT_S)
    except Exception as exc:
        logger.debug("Blocking layer detection non-critical failure: %s", exc)
        return None
    if not isinstance(found, dict) or not isinstance(found.get("selector"), str):
        return None
    logger.info("Detected blocking layer: role=%s, coverage=%s", found.get("role"), found.get("coverage"))
    return BlockingLayer(
        role=str(found.get("role", "region")),
        coverage=float(found.get("coverage", 0)),
        zIndex=int(found.get("zIndex", 0)),
        selector=found["selector"],
    )


async def layer_refs(page: Page, layer: BlockingLayer) -> frozenset[str]:
    """Refs of every element inside the layer, frames and shadow roots included; empty when it cannot be read."""
    try:
        text = await page.locator(layer["selector"]).aria_snapshot(mode="ai", timeout=_DETECT_TIMEOUT_S * 1000)
    except Exception as exc:
        logger.debug("Blocking layer contents non-critical failure: %s", exc)
        return frozenset()
    return frozenset(_REF_TOKEN_RE.findall(text))


async def detect_hover_surfaces(page: Page) -> list[dict[str, object]]:
    """Detect interactive trigger elements that reveal hover surfaces.

    Returns:
        List of dicts: [{triggerName, triggerRole, subItems: [...]}]
    """
    from .detector_scripts import HOVER_SURFACE_SCRIPT

    try:
        surfaces = await asyncio.wait_for(page.evaluate(HOVER_SURFACE_SCRIPT), timeout=_DETECT_TIMEOUT_S)
    except Exception as exc:
        logger.debug("Hover surfaces detection non-critical failure: %s", exc)
        return []
    if not isinstance(surfaces, list):
        return []
    logger.info("Detected %d hover surfaces", len(surfaces))
    return surfaces
