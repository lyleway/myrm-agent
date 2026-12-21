"""A seeded chat page for the nodes that drag something onto the composer, and the readings those nodes assert on.

[INPUT]
- tests.support.chrome_drag_drop (POS: trusted drags and the audit of what the page did with their events)
- tests.support.chrome_mcp_e2e (POS: the page driver and the state waits)
- tests.support.chrome_workspace_files (POS: the seeded chat, opening it, and the interface copy in every language)

[OUTPUT]
- composer_page(): a seeded chat open in agent mode, a DevTools session of its own on it, and the Spots a drag goes to
- drag(): one drag of a payload at a spot, and the audit of what the page did with its events
- state_is() / text_shown() / attached_js() / wait_until(): readings of the page and the waits on them
- assert_taken() / assert_refused() / assert_one_reference(): what a taken drag, a refused drag and a cited link look like
- LINK_OVERLAY / FILE_OVERLAY / ARTICLE / ARTICLE_LABEL: the overlays' copy in every language, and the link the nodes drag

[POS]
Shared by the Chrome E2E nodes of the composer's drop zones. The nodes own the scenarios; this module owns how a drag is aimed at
the page and how the page's answer is read.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

from tests.support.chrome_drag_drop import DragEventRecord, DragPayload, TrustedDrag, install_drag_audit, read_drag_audit
from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    get_e2e_api_url,
    get_e2e_ui_url,
    prepare_e2e_ui_session,
    wait_for_state,
)
from tests.support.chrome_mcp_e2e.devtools_session import DevToolsSession, page_devtools_session
from tests.support.chrome_workspace_files import locale_labels, open_chat_page, seed_chat_with_files

ARTICLE = "https://example.com/docs/guide?ref=drag"
ARTICLE_LABEL = "example.com/docs/guide"

LINK_OVERLAY = locale_labels("chat", "dragDrop.linkTitle")
FILE_OVERLAY = locale_labels("chat", "dragDrop.title")

Point = tuple[float, float]


@dataclass(frozen=True)
class Spots:
    """Where a drag goes: onto the text box, onto the composer card where nothing takes typed text, and off the composer."""

    box: Point
    card_padding: Point
    outside: Point


# The page's drop zones refuse a file in fast mode, and a fresh chat may open in it: the agent mode is what these nodes test.
_AGENT_MODE_JS = """(() => {
  window.__MYRM_E2E_CHAT__?.setActionMode?.('agent');
  return { ok: true };
})()"""

# A spot is only ready once the browser would hand a drag there to the composer: the boot screen covers the page for a moment
# after it opens, and a drag over it never reaches the composer.
_SPOTS_JS = """(() => {
  const input = document.querySelector('[data-chat-input]');
  const card = document.querySelector('[data-chat-composer]');
  if (!input || !card) return { ready: false };
  const boxRect = input.getBoundingClientRect();
  const cardRect = card.getBoundingClientRect();
  if (boxRect.width === 0 || cardRect.width === 0) return { ready: false };
  const box = [boxRect.left + boxRect.width / 2, boxRect.top + boxRect.height / 2];
  // The card's own padding: inside the composer, over nothing that takes typed text.
  const cardPadding = [cardRect.left + 6, cardRect.top + cardRect.height / 2];
  // Above the card, over the conversation: a pointer that moves there leaves the composer.
  const outside = [box[0], cardRect.top / 2];
  const away = document.elementFromPoint(...outside);
  const ready =
    input.contains(document.elementFromPoint(...box)) &&
    card.contains(document.elementFromPoint(...cardPadding)) &&
    Boolean(away) &&
    !card.contains(away);
  return { ready, box, cardPadding, outside };
})()"""

_STATE_JS = """(() => {
  const state = window.__myrmChatStore?.getState?.();
  const references = Array.isArray(state?.mentionReferences) ? state.mentionReferences : [];
  const strip = document.querySelector('[data-testid="composer-context-chip-strip"]');
  return {
    references: references.map((ref) => ({ type: ref.type, url: ref.url ?? null, label: ref.label ?? null })),
    chips: strip ? strip.innerText : '',
    text: document.querySelector('[data-chat-input]')?.value ?? '',
    files: Array.from(document.querySelectorAll('p[title]')).map((el) => el.getAttribute('title')),
    loading: Boolean(state?.loading),
  };
})()"""


def state_is(condition: str) -> str:
    """A page script that is ready once ``condition`` (an expression over ``state``) holds; it reports the state either way."""
    return f"(() => {{ const state = {_STATE_JS}; return {{ ready: Boolean({condition}), ...state }}; }})()"


def text_shown(texts: Sequence[str], *, shown: bool) -> str:
    """A page script that is ready once any of ``texts`` (one copy per language) is on the page, or is not."""
    return f"""(() => {{
  const text = document.body.innerText;
  const present = {json.dumps(list(texts))}.some((copy) => text.includes(copy));
  return {{ ready: present === {json.dumps(shown)}, present }};
}})()"""


def attached_js(name: str) -> str:
    """The staged file shows up as a pill labelled with its name; the pill spins until the upload has answered."""
    return f"""(() => {{
  const label = Array.from(document.querySelectorAll('p[title]')).find((el) => el.getAttribute('title') === {json.dumps(name)});
  const pill = label ? label.closest('div.rounded-full') : null;
  return {{ ready: Boolean(label) && !(pill && pill.querySelector('.animate-spin')) }};
}})()"""


def wait_until(client: ChromeMcpClient, page: McpPage, script: str, *, timeout_sec: float = 30.0) -> dict[str, object]:
    return wait_for_state(client, page, script, timeout_sec=timeout_sec)


def _point(value: object) -> Point:
    assert isinstance(value, list) and len(value) == 2, value
    x, y = value
    assert isinstance(x, int | float) and isinstance(y, int | float), value
    return float(x), float(y)


def find_spots(client: ChromeMcpClient, page: McpPage) -> Spots:
    found = wait_until(client, page, _SPOTS_JS)
    return Spots(box=_point(found["box"]), card_padding=_point(found["cardPadding"]), outside=_point(found["outside"]))


@contextmanager
def composer_page() -> Iterator[tuple[ChromeMcpClient, McpPage, DevToolsSession, Spots]]:
    """A seeded chat open in agent mode, a DevTools session of its own on the page, and the spots a drag goes to."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    chat = seed_chat_with_files(api_url, get_e2e_ui_url(), {})
    with open_chat_page(chat) as (client, page), page_devtools_session(page) as cdp:
        client.evaluate(page, _AGENT_MODE_JS, timeout_sec=15.0)
        yield client, page, cdp, find_spots(client, page)


def drag(
    client: ChromeMcpClient,
    page: McpPage,
    cdp: DevToolsSession,
    payload: DragPayload,
    spot: Point,
    *,
    overlay: Sequence[str] | None,
) -> list[DragEventRecord]:
    """Enter, hover and drop ``payload`` at ``spot``; the audit of what the page did with those events.

    ``overlay`` names the overlay (its text in every language) that must show while the drag hovers; ``None`` means no overlay may.
    """
    install_drag_audit(client, page)
    trusted = TrustedDrag(cdp, payload)
    try:
        trusted.enter(*spot)
        if overlay is not None:
            wait_until(client, page, text_shown(overlay, shown=True), timeout_sec=15.0)
        trusted.over(*spot)
        if overlay is None:
            wait_until(client, page, text_shown(LINK_OVERLAY + FILE_OVERLAY, shown=False), timeout_sec=15.0)
        trusted.drop(*spot)
    except BaseException:
        # A drag left open would hold the browser in its drag session for whatever the page does next.
        trusted.cancel(*spot)
        raise
    return read_drag_audit(client, page)


def of_kind(records: Sequence[DragEventRecord], kind: str) -> list[DragEventRecord]:
    return [record for record in records if record.kind == kind]


def only_drop(records: Sequence[DragEventRecord]) -> DragEventRecord:
    drops = of_kind(records, "drop")
    assert len(drops) == 1 and drops[0].trusted, records
    return drops[0]


def assert_taken(records: Sequence[DragEventRecord]) -> None:
    """The page cancelled every enter, hover and the drop: nothing is left for the browser to do with the drag."""
    assert only_drop(records).default_prevented, records
    for kind in ("dragenter", "dragover"):
        assert of_kind(records, kind), (kind, records)
        assert all(record.default_prevented for record in of_kind(records, kind)), (kind, records)


def assert_refused(records: Sequence[DragEventRecord]) -> None:
    """The page cancelled every enter and hover and told the browser no drop is allowed there, so the browser acts on nothing.

    The browser then delivers no ``drop`` at all (it ends the drag with a ``dragleave``); a drop it did deliver would be cancelled too.
    """
    for kind in ("dragenter", "dragover"):
        events = of_kind(records, kind)
        assert events, (kind, records)
        assert all(event.default_prevented and event.drop_effect == "none" for event in events), (kind, records)
    assert all(drop.default_prevented for drop in of_kind(records, "drop")), records


def assert_one_reference(state: dict[str, object], url: str, label: str) -> None:
    assert state["references"] == [{"type": "url", "url": url, "label": label}], state
    assert label in str(state["chips"]), state
    # The address is a reference now, not text in the message.
    assert state["text"] == "", state
