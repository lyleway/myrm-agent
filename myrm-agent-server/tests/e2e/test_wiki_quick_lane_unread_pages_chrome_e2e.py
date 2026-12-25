"""Chrome E2E: the chat's wiki quick lane names the retrieved pages its answer was not built from, and saving the answer leaves the note out.

The quick lane answers a question from the wiki without a model: it reads the first pages of what the query retrieves, so the pages
it leaves unread are named after the answer. Nothing between the composer and the page is stubbed: the real composer sends the turn,
the real server picks the lane and queries a real vault of 22 pages, and the page draws the reply. The only model is a scripted local
endpoint, so the test holds no key and reaches no model: the lane calls none, and a turn that wrongly ran the agent would offer tools
to the endpoint and fail the test.

Contract asserted:

* the lane answers the question (`wiki_knowledge`), and no request that offers tools reaches the model;
* the reply is the page text of what the query read, then the note: the heading `Retrieved pages not read` and the line
  `Read N of M retrieved pages. Not read: [[page]], ...`, where N is the number of pages the text holds and the pages named are
  M - N distinct pages of the register the question asks about that the text does not hold; the page draws the reply, not its
  error screen, with the heading and that line under it, and the server stored the same text;
* after a reload the page draws the stored reply with the same note, and the evidence button counts as many sources as the stream
  announced, its sheet showing one card for each;
* saving the answer to the wiki from the message's own button, before any reload, stages a draft that records the stored message,
  holds the answer, and neither the note nor the pages it names.
* a question whose retrieved pages were all read gets the reply alone: no note in the stream, the store or the page.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_wiki_quick_lane_unread_pages_chrome_e2e.py
"""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path

import pytest

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    reload_mcp_page,
    wait_for_state,
)
from tests.support.chrome_skill_hooks_composer import agent_bound, drive_chat_turn
from tests.support.chrome_skill_hooks_live_e2e import new_agent_chat, setup_auto_approving_agent
from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.scripted_openai_endpoint import MODEL_ID, ChatRequest, Reply, ScriptedOpenAIEndpoint

# A library far past the page window. Only the first pages are kept in the register the question names, and the register id is a term
# no other page holds: whatever order the query ranks in, the pages it retrieves are the register's, more than the answer can hold.
_PAGE_COUNT = 22
_REGISTER_PAGES = 7
_TURN_TIMEOUT_SEC = 90.0
_UI_WAIT_SEC = 60.0

_NOTE_TITLE = "Retrieved pages not read"
_NOTE_LINE_RE = re.compile(r"Read (\d+) of (\d+) retrieved pages\. Not read: (.+)")
_QUESTION = "How many herds are kept in herd register {register}?"
_LANE = "wiki_knowledge"

# Both locales of the page: the test does not pin one.
_SAVE_TO_WIKI_LABELS = ("Compound to Wiki (Pending Review)", "沉淀到 Wiki（待审核）")
_STAGE_LABELS = ("Stage for Review", "提交审核")

_LANE_REPLY_JS = """(() => {
  const store = window.__myrmChatStore?.getState?.();
  const messages = Array.isArray(store?.messages) ? store.messages : [];
  const answer = [...messages].reverse().find((m) => m?.role === 'assistant');
  const content = String(answer?.content || '');
  const streaming = Boolean(store?.isStreaming || store?.loading);
  return {
    ready: !streaming && content.length > 0 && Boolean(answer?.messageId) && Boolean(answer?.completionStatus),
    lane: answer?.executionLane ?? null,
    messageId: answer?.messageId ?? null,
    wikiSourceCount: answer?.wikiSourceCount ?? null,
    sourceCount: Array.isArray(answer?.sources) ? answer.sources.length : 0,
    content,
  };
})()"""

# The note as the page draws it: a heading and the line under it, rendered and not hidden by any style. The checks read the DOM and
# computed styles, not screen geometry: the browser window of this suite can go offscreen, where Chrome pauses rendering
# (see `wait_for_state`). Only a rendered note ends the wait (a reply the page has not laid out yet has no box), and the app's error
# page, which replaces the whole tree when a component throws while drawing the reply, ends it at once instead of timing out.
_NOTE_ON_PAGE_JS = """((title) => {
  const roots = [...document.querySelectorAll('[data-test-id="assistant-message"]')];
  const root = roots[roots.length - 1];
  const headings = root ? [...root.querySelectorAll('h1,h2,h3,h4,h5,h6')] : [];
  const heading = headings.find((h) => h.textContent.trim() === title);
  const line = heading ? heading.nextElementSibling : null;
  const crashed = /应用出错了|Something went wrong/.test(document.body.innerText);
  const state = { crashed, headings: headings.map((h) => h.tagName + ':' + h.textContent.trim()) };
  const rendered = (element) => {
    for (let node = element; node && node !== document.body; node = node.parentElement) {
      const style = getComputedStyle(node);
      if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) return false;
    }
    return element.getClientRects().length > 0;
  };
  if (!heading || !line || !rendered(heading) || !rendered(line)) return { ...state, ready: crashed };
  const style = getComputedStyle(heading);
  return {
    ...state,
    ready: true,
    headingTag: heading.tagName,
    headingFontPx: parseFloat(style.fontSize),
    headingWeight: Number(style.fontWeight),
    line: line.textContent.trim(),
  };
})"""

# Only the newest reply is searched for the note heading: a note belongs to the message that names the unread pages.
_REPLY_ON_PAGE_JS = """((title) => {
  const roots = [...document.querySelectorAll('[data-test-id="assistant-message"]')];
  const text = roots.length ? roots[roots.length - 1].innerText : '';
  const crashed = /应用出错了|Something went wrong/.test(document.body.innerText);
  return { ready: crashed || text.trim().length > 0, crashed, hasNote: text.includes(title) };
})"""

_CLICK_BY_LABEL_JS = """((labels) => {
  const buttons = [...document.querySelectorAll('button[aria-label]')]
    .filter((b) => labels.includes(b.getAttribute('aria-label')));
  const button = buttons[buttons.length - 1];
  if (!button) return { ok: false, err: 'button-missing' };
  button.click();
  return { ok: true };
})"""

_STAGE_DIALOG_JS = """((labels) => {
  const dialog = document.querySelector('[role="dialog"]');
  const button = dialog ? [...dialog.querySelectorAll('button')].find((b) => labels.includes(b.textContent.trim())) : null;
  if (!button) return { ready: false };
  if (button.disabled) return { ready: false, disabled: true };
  button.click();
  return { ready: true };
})"""

_NO_DIALOG_JS = """(() => ({ ready: !document.querySelector('[role="dialog"]') }))()"""

_OPEN_EVIDENCE_JS = """(() => {
  const button = document.querySelector('[data-testid="memory-citations-button"]');
  if (!button) return { ok: false, err: 'evidence-button-missing' };
  button.click();
  return { ok: true };
})()"""

_EVIDENCE_CARDS_JS = """(() => {
  const dialog = document.querySelector('[role="dialog"]');
  const cards = dialog ? [...dialog.querySelectorAll('span')].filter((s) => /^\\[\\d+\\]$/.test(s.textContent.trim())) : [];
  return { ready: cards.length > 0, cardCount: cards.length };
})()"""


def _call(expression: str, argument: object) -> str:
    return f"({expression})({json.dumps(argument, ensure_ascii=False)})"


def _scripted_model(_request: ChatRequest) -> Reply:
    """Any helper call the chat makes (a title, say) gets a short answer; the lane makes none."""
    return Reply(text="ok")


def _as_dict(value: object) -> dict[str, object]:
    assert isinstance(value, dict), value
    return value


def _route_models_to(monkeypatch: pytest.MonkeyPatch, endpoint: ScriptedOpenAIEndpoint) -> None:
    """The provider seeding reads these keys of the process environment: the default models become the scripted route."""
    for prefix in ("BASIC", "LITE"):
        monkeypatch.setenv(f"{prefix}_BASE_URL", endpoint.base_url)
        monkeypatch.setenv(f"{prefix}_MODEL", f"scripted/{MODEL_ID}")
        monkeypatch.setenv(f"{prefix}_API_KEY", "scripted-key")


def _seed_pages(
    api_url: str, agent_id: str, register: str, page_count: int = _PAGE_COUNT, register_count: int = _REGISTER_PAGES
) -> tuple[dict[str, str], frozenset[str]]:
    """Publish one page per herd through the real apply route.

    Returns each page name with the code only that page holds, and the names of the pages kept in the asked register.
    """
    codes: dict[str, str] = {}
    in_register: set[str] = set()
    for number in range(1, page_count + 1):
        # Already in the form the vault files a page under, so the name the note lists is the name seeded here.
        name = f"herd-{number:02d}"
        page_register = register if number <= register_count else uuid.uuid4().hex[:6]
        code = f"HC-{uuid.uuid4().hex[:8].upper()}"
        applied = _as_dict(
            http_json(
                "POST",
                f"{api_url}/api/v1/wiki/apply?agent_id={agent_id}&caller=settings",
                body={
                    "op": "create_note",
                    "concept_name": name,
                    "body": f"Herd {number:02d} is kept in herd register {page_register} with the herd code {code}.",
                    "page_type": "entity",
                },
            )
        )
        assert applied.get("success") is True, f"{name} was not written: {applied}"
        assert applied.get("staged_for_review") is False, f"{name} waits for a review, so no query can retrieve it: {applied}"
        codes[name] = code
        if page_register == register:
            in_register.add(name)
    return codes, frozenset(in_register)


def _read_pages(answer: str, codes: dict[str, str]) -> dict[str, str]:
    """The pages whose code the answer text holds: the ones the query read."""
    return {name: code for name, code in codes.items() if code in answer}


def _stored_assistant_message(api_url: str, chat_id: str) -> tuple[str, str]:
    """The id and text of the reply the server stored for the chat once it is there: what a reload of the chat shows."""
    deadline = time.monotonic() + _UI_WAIT_SEC
    while time.monotonic() < deadline:
        stored = _as_dict(http_json("GET", f"{api_url}/api/v1/chats/{chat_id}/messages"))
        messages = _as_dict(stored.get("data")).get("messages")
        assert isinstance(messages, list), stored
        replies = [_as_dict(m) for m in messages if isinstance(m, dict) and m.get("role") == "assistant"]
        if replies:
            assert len(replies) == 1, f"the chat should hold one reply: {replies}"
            return str(replies[0]["messageId"]), str(replies[0]["content"])
        time.sleep(1.0)
    pytest.fail(f"the server stored no reply for chat {chat_id} within {_UI_WAIT_SEC}s")


def _staged_draft(api_url: str, agent_id: str, message_id: str) -> str:
    """The proposed content of the pending edit the save button staged for this message, once it is there."""
    deadline = time.monotonic() + _UI_WAIT_SEC
    while time.monotonic() < deadline:
        pending = _as_dict(http_json("GET", f"{api_url}/api/v1/wiki/pending?agent_id={agent_id}"))
        edits = pending.get("pending_edits")
        assert isinstance(edits, list), pending
        for edit in edits:
            proposed = str(_as_dict(edit).get("proposed_content") or "")
            if message_id in proposed:
                return proposed
        time.sleep(1.0)
    pytest.fail(f"the save button staged no draft for message {message_id} within {_UI_WAIT_SEC}s")


class _LaneTurn:
    """What the open page shows and does once the turn is sent: the lane's reply, its note, its sources, and the save to the wiki."""

    def __init__(self, api_url: str, agent_id: str, chat_id: str, codes: dict[str, str], register_pages: frozenset[str]):
        self.api_url, self.agent_id, self.chat_id = api_url, agent_id, chat_id
        self.codes, self.register_pages = codes, register_pages

    def __call__(self, client: ChromeMcpClient, page: McpPage) -> None:
        reply = wait_for_state(client, page, _LANE_REPLY_JS, timeout_sec=_TURN_TIMEOUT_SEC)
        print(f"E2E_WIKI_LANE_REPLY: {json.dumps(reply, ensure_ascii=False)}", flush=True)
        assert reply.get("lane") == _LANE, f"the question did not take the wiki lane: {reply}"
        content = str(reply["content"])
        named = self._check_note_text(content, reply)
        self._check_note_on_page(client, page, named, "live")
        stored_id, stored_text = _stored_assistant_message(self.api_url, self.chat_id)
        assert stored_text == content, "the server stored another text than the page shows"
        # The save runs on the streamed reply, which the page still names by its request id; the draft must record the stored row.
        self._check_staged_draft(client, page, stored_id, content, named)
        reload_mcp_page(client, page)
        self._check_note_on_page(client, page, named, "reloaded")
        self._check_source_cards(client, page, int(str(reply["sourceCount"])))

    def _check_note_text(self, content: str, reply: dict[str, object]) -> list[str]:
        """The reply is the page text, then the note; returns the page names the note lists."""
        answer, separator, note = content.partition(f"\n\n## {_NOTE_TITLE}\n")
        assert separator, f"the reply carries no note: {content!r}"
        line = _NOTE_LINE_RE.fullmatch(note)
        assert line, f"the note line has another shape: {note!r}"
        read, retrieved = int(line[1]), int(line[2])
        named = re.findall(r"\[\[(.+?)\]\]", line[3])
        read_pages = _read_pages(answer, self.codes)
        assert read == len(read_pages) > 0, f"the note says {read} pages were read, the text holds {len(read_pages)}: {note!r}"
        assert len(set(named)) == len(named) == retrieved - read, f"the note does not list the pages the text lacks: {note!r}"
        # Only the register's pages can match the question, so the pages read and the pages named are all of them.
        assert set(read_pages) <= self.register_pages, f"the text holds pages of another register: {sorted(read_pages)}"
        assert set(named) <= self.register_pages - set(read_pages), (
            f"the note lists pages the text holds or the register lacks: {named}"
        )
        assert reply["wikiSourceCount"] == reply["sourceCount"] != 0, (
            f"the sources differ from what the stream announced: {reply}"
        )
        return named

    def _check_note_on_page(self, client: ChromeMcpClient, page: McpPage, named: list[str], stage: str) -> None:
        drawn = wait_for_state(client, page, _call(_NOTE_ON_PAGE_JS, _NOTE_TITLE), timeout_sec=_UI_WAIT_SEC)
        print(f"E2E_WIKI_LANE_NOTE_ON_PAGE[{stage}]: {json.dumps(drawn, ensure_ascii=False)}", flush=True)
        assert not drawn["crashed"], f"the page showed its error screen instead of the reply: {drawn}"
        assert drawn["headingTag"] == "H2", f"the note title is not drawn as a level-2 heading: {drawn}"
        line = str(drawn["line"])
        assert line.startswith("Read ") and all(f"[[{name}]]" in line for name in named), drawn

    def _check_staged_draft(
        self, client: ChromeMcpClient, page: McpPage, message_id: str, content: str, named: list[str]
    ) -> None:
        """Press the message's own save button and its confirm: the draft holds the answer and not the note."""
        clicked = client.evaluate(page, _call(_CLICK_BY_LABEL_JS, list(_SAVE_TO_WIKI_LABELS)), timeout_sec=15.0)
        assert _as_dict(clicked).get("ok") is True, f"the message has no save-to-wiki button: {clicked}"
        wait_for_state(client, page, _call(_STAGE_DIALOG_JS, list(_STAGE_LABELS)), timeout_sec=_UI_WAIT_SEC)
        draft = _staged_draft(self.api_url, self.agent_id, message_id)
        read_codes = _read_pages(content, self.codes).values()
        assert read_codes and all(code in draft for code in read_codes), f"the draft lacks the answer: {draft!r}"
        assert _NOTE_TITLE not in draft and "Not read:" not in draft, f"the note reached the draft: {draft!r}"
        assert not any(f"[[{name}]]" in draft for name in named), f"a page the note named reached the draft: {draft!r}"

    def _check_source_cards(self, client: ChromeMcpClient, page: McpPage, source_count: int) -> None:
        """Open the evidence sheet of the message once the save dialog has closed: one card for each source."""
        wait_for_state(client, page, _NO_DIALOG_JS, timeout_sec=_UI_WAIT_SEC)
        opened = client.evaluate(page, _OPEN_EVIDENCE_JS, timeout_sec=15.0)
        assert _as_dict(opened).get("ok") is True, f"the message has no evidence button: {opened}"
        sheet = wait_for_state(client, page, _EVIDENCE_CARDS_JS, timeout_sec=_UI_WAIT_SEC)
        assert sheet["cardCount"] == source_count, (
            f"the evidence sheet shows {sheet['cardCount']} cards for {source_count} sources"
        )


class _AllReadTurn:
    """What the open page shows once the lane answered from pages it read in full: the reply alone, with no note."""

    def __init__(self, api_url: str, chat_id: str, codes: dict[str, str]):
        self.api_url, self.chat_id, self.codes = api_url, chat_id, codes

    def __call__(self, client: ChromeMcpClient, page: McpPage) -> None:
        reply = wait_for_state(client, page, _LANE_REPLY_JS, timeout_sec=_TURN_TIMEOUT_SEC)
        print(f"E2E_WIKI_LANE_ALL_READ_REPLY: {json.dumps(reply, ensure_ascii=False)}", flush=True)
        assert reply.get("lane") == _LANE, f"the question did not take the wiki lane: {reply}"
        content = str(reply["content"])
        assert all(code in content for code in self.codes.values()), f"the reply lacks a page's code: {content!r}"
        assert _NOTE_TITLE not in content, f"a note follows the reply although every retrieved page was read: {content!r}"
        assert reply["wikiSourceCount"] == reply["sourceCount"] != 0, f"the sources differ from the stream: {reply}"
        drawn = wait_for_state(client, page, _call(_REPLY_ON_PAGE_JS, _NOTE_TITLE), timeout_sec=_UI_WAIT_SEC)
        assert not drawn["crashed"], f"the page showed its error screen instead of the reply: {drawn}"
        assert drawn["hasNote"] is False, f"the page draws a note under the reply: {drawn}"
        _, stored_text = _stored_assistant_message(self.api_url, self.chat_id)
        assert stored_text == content, "the server stored another text than the page shows"


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="STANDARD", private_reason="global_write_non_namespace"
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_quick_lane_answer_names_the_retrieved_pages_it_did_not_read(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger, monkeypatch: pytest.MonkeyPatch
) -> None:
    """22 pages, a counting question from the real composer: the reply ends with the note, the saved draft has none."""
    endpoint = ScriptedOpenAIEndpoint(_scripted_model)
    try:
        _route_models_to(monkeypatch, endpoint)
        api_url = get_e2e_api_url()
        agent_id = setup_auto_approving_agent(e2e_resource_ledger, "Answer from the wiki.", ("wiki",))
        probe = new_agent_chat(tmp_path, e2e_resource_ledger, "wikilane", agent_id)

        register = uuid.uuid4().hex[:6]
        codes, register_pages = _seed_pages(api_url, agent_id, register)
        question = _QUESTION.format(register=register)

        turn = _LaneTurn(api_url, agent_id, probe.chat_id, codes, register_pages)
        drive_chat_turn(get_e2e_ui_url(), probe, question, invoke_skill=False, before_send=agent_bound(agent_id), while_open=turn)
        agent_calls = [request for request in endpoint.requests if request.tool_names]
        assert not agent_calls, f"the lane answered, yet {len(agent_calls)} agent request(s) reached the model"
    finally:
        endpoint.close()


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="STANDARD", private_reason="global_write_non_namespace"
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.parametrize("pages", (2, 3))
def test_b_quick_lane_answer_whose_pages_were_all_read_carries_no_note(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger, monkeypatch: pytest.MonkeyPatch, pages: int
) -> None:
    """Every retrieved page read, at two pages and at the budget of three: the reply is the page text alone, no model called."""
    endpoint = ScriptedOpenAIEndpoint(_scripted_model)
    try:
        _route_models_to(monkeypatch, endpoint)
        api_url = get_e2e_api_url()
        agent_id = setup_auto_approving_agent(e2e_resource_ledger, "Answer from the wiki.", ("wiki",))
        probe = new_agent_chat(tmp_path, e2e_resource_ledger, "wikilaneall", agent_id)

        register = uuid.uuid4().hex[:6]
        codes, _ = _seed_pages(api_url, agent_id, register, page_count=pages, register_count=pages)
        question = _QUESTION.format(register=register)

        turn = _AllReadTurn(api_url, probe.chat_id, codes)
        drive_chat_turn(get_e2e_ui_url(), probe, question, invoke_skill=False, before_send=agent_bound(agent_id), while_open=turn)
        agent_calls = [request for request in endpoint.requests if request.tool_names]
        assert not agent_calls, f"the lane answered, yet {len(agent_calls)} agent request(s) reached the model"
    finally:
        endpoint.close()
