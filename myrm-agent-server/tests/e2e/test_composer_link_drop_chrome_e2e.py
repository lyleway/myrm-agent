"""Chrome E2E: a link dragged onto the composer is cited as a ``url`` reference, and every other drag still lands where it belongs.

Real browser, real page, trusted drag events (``Input.dispatchDragEvent``) carrying the data Chromium builds for each kind of drag:
the drop zones of the composer are judged on what the browser withholds before the drop and on what it does with an event nobody
took, which an event built inside the page cannot show. The page keeps a capture-phase audit of every drag event it receives with
the verdict of its handlers, so "the page took it" is read off the event and not guessed from the result. No model is called.

- a link dropped on the composer: the link overlay shows while it hovers, the drop is taken (the browser opens no tab), the chat
  store holds one ``url`` reference whose chip names host and path, and no address is typed into the text box
- a picture dropped on its own (only its address, no file bytes): the same, with the address of the picture
- a text dropped on the text box is typed there by the browser: the page leaves it alone, shows no overlay and adds no reference
- a text dragged over the composer where nothing takes text shows no overlay and leaves again, a file drag after it still shows
  its overlay and takes it away on leaving (the text drag left no count behind), and a text dropped there is refused: the page
  cancels it and the browser delivers no drop
- a file dropped on the composer is still attached
- while a turn runs, a link is still cited and a file is refused

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_composer_link_drop_chrome_e2e.py
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.support.chrome_chat_page_observe import turn_state, wait_until_the_turn_ends
from tests.support.chrome_chat_page_stop import press_stop
from tests.support.chrome_drag_drop import (
    DragEventRecord,
    DragPayload,
    TrustedDrag,
    bare_image_drag,
    file_drag,
    install_drag_audit,
    link_drag,
    read_drag_audit,
    text_drag,
)
from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    get_e2e_api_url,
    get_e2e_ui_url,
    prepare_e2e_ui_session,
    wait_for_state,
)
from tests.support.chrome_mcp_e2e.devtools_session import DevToolsSession, page_devtools_session
from tests.support.chrome_skill_hooks_composer import agent_bound, drive_chat_turn
from tests.support.chrome_skill_hooks_live_e2e import BASH_TOOL, SkillChat, new_agent_chat, setup_auto_approving_agent
from tests.support.chrome_workspace_files import locale_labels, open_chat_page, seed_chat_with_files
from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.scripted_openai_endpoint import MODEL_ID, ChatRequest, Reply, ScriptedOpenAIEndpoint

_ARTICLE = "https://example.com/docs/guide?ref=drag"
_ARTICLE_LABEL = "example.com/docs/guide"
_PICTURE = "https://example.com/img/diagram.png"
_PICTURE_LABEL = "example.com/img/diagram.png"

_LINK_OVERLAY = locale_labels("chat", "dragDrop.linkTitle")
_FILE_OVERLAY = locale_labels("chat", "dragDrop.title")

_Point = tuple[float, float]


@dataclass(frozen=True)
class _Spots:
    """Where a drag goes: onto the text box, onto the composer card where nothing takes typed text, and off the composer."""

    box: _Point
    card_padding: _Point
    outside: _Point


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


def _state_is(condition: str) -> str:
    """A page script that is ready once ``condition`` (an expression over ``state``) holds; it reports the state either way."""
    return f"(() => {{ const state = {_STATE_JS}; return {{ ready: Boolean({condition}), ...state }}; }})()"


def _overlay_is(titles: Sequence[str], *, shown: bool) -> str:
    return f"""(() => {{
  const text = document.body.innerText;
  const present = {json.dumps(list(titles))}.some((title) => text.includes(title));
  return {{ ready: present === {json.dumps(shown)}, present }};
}})()"""


def _attached_js(name: str) -> str:
    """The staged file shows up as a pill labelled with its name; the pill spins until the upload has answered."""
    return f"""(() => {{
  const label = Array.from(document.querySelectorAll('p[title]')).find((el) => el.getAttribute('title') === {json.dumps(name)});
  const pill = label ? label.closest('div.rounded-full') : null;
  return {{ ready: Boolean(label) && !(pill && pill.querySelector('.animate-spin')) }};
}})()"""


def _wait(client: ChromeMcpClient, page: McpPage, script: str, *, timeout_sec: float = 30.0) -> dict[str, object]:
    return wait_for_state(client, page, script, timeout_sec=timeout_sec)


def _point(value: object) -> _Point:
    assert isinstance(value, list) and len(value) == 2, value
    x, y = value
    assert isinstance(x, int | float) and isinstance(y, int | float), value
    return float(x), float(y)


def _spots(client: ChromeMcpClient, page: McpPage) -> _Spots:
    found = _wait(client, page, _SPOTS_JS)
    return _Spots(box=_point(found["box"]), card_padding=_point(found["cardPadding"]), outside=_point(found["outside"]))


@contextmanager
def _composer_page() -> Iterator[tuple[ChromeMcpClient, McpPage, DevToolsSession, _Spots]]:
    """A seeded chat open in agent mode, a DevTools session of its own on the page, and the spots a drag goes to."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    chat = seed_chat_with_files(api_url, get_e2e_ui_url(), {})
    with open_chat_page(chat) as (client, page), page_devtools_session(page) as cdp:
        client.evaluate(page, _AGENT_MODE_JS, timeout_sec=15.0)
        yield client, page, cdp, _spots(client, page)


def _drag(
    client: ChromeMcpClient,
    page: McpPage,
    cdp: DevToolsSession,
    payload: DragPayload,
    spot: _Point,
    *,
    overlay: Sequence[str] | None,
) -> list[DragEventRecord]:
    """Enter, hover and drop ``payload`` at ``spot``; the audit of what the page did with those events.

    ``overlay`` names the overlay (its text in every language) that must show while the drag hovers; ``None`` means no overlay may.
    """
    install_drag_audit(client, page)
    drag = TrustedDrag(cdp, payload)
    try:
        drag.enter(*spot)
        if overlay is not None:
            _wait(client, page, _overlay_is(overlay, shown=True), timeout_sec=15.0)
        drag.over(*spot)
        if overlay is None:
            _wait(client, page, _overlay_is(_LINK_OVERLAY + _FILE_OVERLAY, shown=False), timeout_sec=15.0)
        drag.drop(*spot)
    except BaseException:
        # A drag left open would hold the browser in its drag session for whatever the page does next.
        drag.cancel(*spot)
        raise
    return read_drag_audit(client, page)


def _of_kind(records: Sequence[DragEventRecord], kind: str) -> list[DragEventRecord]:
    return [record for record in records if record.kind == kind]


def _only_drop(records: Sequence[DragEventRecord]) -> DragEventRecord:
    drops = _of_kind(records, "drop")
    assert len(drops) == 1 and drops[0].trusted, records
    return drops[0]


def _assert_taken(records: Sequence[DragEventRecord]) -> None:
    """The page cancelled every enter, hover and the drop: nothing is left for the browser to do with the drag."""
    assert _only_drop(records).default_prevented, records
    for kind in ("dragenter", "dragover"):
        assert _of_kind(records, kind), (kind, records)
        assert all(record.default_prevented for record in _of_kind(records, kind)), (kind, records)


def _assert_refused(records: Sequence[DragEventRecord]) -> None:
    """The page cancelled every enter and hover and told the browser no drop is allowed there, so the browser acts on nothing.

    The browser then delivers no ``drop`` at all (it ends the drag with a ``dragleave``); a drop it did deliver would be cancelled too.
    """
    for kind in ("dragenter", "dragover"):
        events = _of_kind(records, kind)
        assert events, (kind, records)
        assert all(event.default_prevented and event.drop_effect == "none" for event in events), (kind, records)
    assert all(drop.default_prevented for drop in _of_kind(records, "drop")), records


def _assert_one_reference(state: dict[str, object], url: str, label: str) -> None:
    assert state["references"] == [{"type": "url", "url": url, "label": label}], state
    assert label in str(state["chips"]), state
    # The address is a reference now, not text in the message.
    assert state["text"] == "", state


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_link_dropped_on_the_composer_becomes_a_url_chip_and_is_not_typed_into_the_box() -> None:
    with _composer_page() as (client, page, cdp, spots):
        records = _drag(client, page, cdp, link_drag(_ARTICLE, title="A guide"), spots.box, overlay=_LINK_OVERLAY)

        _assert_taken(records)
        # The browser is told this drag may become a link, so the cursor says so.
        assert _of_kind(records, "dragover")[-1].drop_effect == "link", records
        _assert_one_reference(_wait(client, page, _state_is("state.references.length === 1")), _ARTICLE, _ARTICLE_LABEL)
        _wait(client, page, _overlay_is(_LINK_OVERLAY, shown=False), timeout_sec=15.0)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_picture_dropped_on_its_own_becomes_a_url_chip_of_its_address() -> None:
    with _composer_page() as (client, page, cdp, spots):
        records = _drag(client, page, cdp, bare_image_drag(_PICTURE), spots.card_padding, overlay=_LINK_OVERLAY)

        _assert_taken(records)
        _assert_one_reference(_wait(client, page, _state_is("state.references.length === 1")), _PICTURE, _PICTURE_LABEL)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_text_dropped_on_the_text_box_is_left_to_the_browser_and_cites_nothing() -> None:
    words = "words dragged out of another page"
    with _composer_page() as (client, page, cdp, spots):
        records = _drag(client, page, cdp, text_drag(words), spots.box, overlay=None)

        # Nobody in the page takes a text: the browser types it into the box, which it only does for a drop nobody cancelled.
        assert not _only_drop(records).default_prevented, records
        state = _wait(client, page, _state_is("state.text.length > 0"))
        assert state["text"] == words and state["references"] == [], state


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_text_dragged_over_the_composer_where_nothing_takes_it_is_cancelled_and_leaves_the_file_overlay_working(
    tmp_path: Path,
) -> None:
    note = tmp_path / "overlay-note.txt"
    note.write_text("note\n", encoding="utf-8")
    with _composer_page() as (client, page, cdp, spots):
        # A text hovers over the card and leaves: no zone takes it, so no overlay shows.
        stray = TrustedDrag(cdp, text_drag("stray words"))
        try:
            stray.enter(*spots.card_padding)
            stray.over(*spots.card_padding)
            _wait(client, page, _overlay_is(_LINK_OVERLAY + _FILE_OVERLAY, shown=False), timeout_sec=15.0)
            stray.over(*spots.outside)
        finally:
            stray.cancel(*spots.outside)

        # A file drag after it shows its overlay and takes it away on leaving: the text drag left no count behind.
        drag = TrustedDrag(cdp, file_drag(note))
        try:
            drag.enter(*spots.box)
            _wait(client, page, _overlay_is(_FILE_OVERLAY, shown=True), timeout_sec=15.0)
            drag.over(*spots.outside)
            _wait(client, page, _overlay_is(_FILE_OVERLAY, shown=False), timeout_sec=15.0)
        finally:
            drag.cancel(*spots.outside)

        # A text dropped there is refused: nothing takes it, and the browser would otherwise act on the drop itself.
        _assert_refused(_drag(client, page, cdp, text_drag("stray words"), spots.card_padding, overlay=None))
        state = _wait(client, page, _state_is("true"))
        assert state["text"] == "" and state["references"] == [], state


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_file_dropped_on_the_composer_is_attached(tmp_path: Path) -> None:
    note = tmp_path / "dropped-note.txt"
    note.write_text("a note dragged in from the desktop\n", encoding="utf-8")
    with _composer_page() as (client, page, cdp, spots):
        records = _drag(client, page, cdp, file_drag(note), spots.box, overlay=_FILE_OVERLAY)

        _assert_taken(records)
        _wait(client, page, _attached_js(note.name), timeout_sec=150.0)
        state = _wait(client, page, _state_is("true"))
        assert state["references"] == [], state


_AGENT_SYSTEM_PROMPT = "You answer the user's question."
_AGENT_TOOLS = ("code_execute",)
_ASK = "Think it over before you answer."
_THINKING_SECONDS = 120.0


def _script(request: ChatRequest) -> Reply:
    """The agent's run thinks for two minutes; any other request (title, suggestions) gets a short answer."""
    if BASH_TOOL not in request.tool_names:
        return Reply(text="ok")
    return Reply(text="The answer.", reasoning="First I work out what is asked.", hold_seconds=_THINKING_SECONDS)


@dataclass(frozen=True)
class _DragsWhileTheTurnRuns:
    """What the user drags onto the composer once the message is sent and the model is still working."""

    probe: SkillChat
    note: Path

    def __call__(self, client: ChromeMcpClient, page: McpPage) -> None:
        _wait(client, page, _state_is("state.loading"), timeout_sec=60.0)
        spots = _spots(client, page)
        with page_devtools_session(page) as cdp:
            # A link is cited like the ``@`` menu's picks are: a running turn does not stop it.
            _assert_taken(_drag(client, page, cdp, link_drag(_ARTICLE), spots.box, overlay=_LINK_OVERLAY))
            state = _wait(client, page, _state_is("state.references.length === 1"))
            assert state["references"] == [{"type": "url", "url": _ARTICLE, "label": _ARTICLE_LABEL}], state
            assert _ARTICLE_LABEL in str(state["chips"]), state

            # A file is not attached while a turn runs: no overlay, and the drag is refused so the browser does not open the file.
            _assert_refused(_drag(client, page, cdp, file_drag(self.note), spots.box, overlay=None))
            state = _wait(client, page, _state_is("true"))
            files = state["files"]
            assert isinstance(files, list) and self.note.name not in files, state
            assert state["references"] == [{"type": "url", "url": _ARTICLE, "label": _ARTICLE_LABEL}], state
        press_stop(client, page)
        wait_until_the_turn_ends(self.probe)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="STANDARD", private_reason="global_write_non_namespace"
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_while_a_turn_runs_a_dropped_link_is_still_cited_and_a_dropped_file_is_refused(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger, monkeypatch: pytest.MonkeyPatch
) -> None:
    note = tmp_path / "refused-note.txt"
    note.write_text("note\n", encoding="utf-8")
    endpoint = ScriptedOpenAIEndpoint(_script)
    try:
        # The live provider seeding follows these keys of the process environment: the runtime's default models become the scripted route.
        for prefix in ("BASIC", "LITE"):
            monkeypatch.setenv(f"{prefix}_BASE_URL", endpoint.base_url)
            monkeypatch.setenv(f"{prefix}_MODEL", f"scripted/{MODEL_ID}")
            monkeypatch.setenv(f"{prefix}_API_KEY", "scripted-key")
        agent_id = setup_auto_approving_agent(e2e_resource_ledger, _AGENT_SYSTEM_PROMPT, _AGENT_TOOLS)
        probe = new_agent_chat(tmp_path, e2e_resource_ledger, "linkdrop", agent_id)
        scenario = _DragsWhileTheTurnRuns(probe, note)
        drive_chat_turn(get_e2e_ui_url(), probe, _ASK, invoke_skill=False, before_send=agent_bound(agent_id), while_open=scenario)
        assert turn_state(probe).get("running") is False, turn_state(probe)
    finally:
        endpoint.close()
