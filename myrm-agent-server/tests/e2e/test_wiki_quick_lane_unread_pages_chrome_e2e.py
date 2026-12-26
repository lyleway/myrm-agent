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
* after a reload the page draws the stored reply with the same note; the evidence button counts the pages the note reads, its sheet
  groups them into that many page sections, and the sheet shows one card for each source the stream announced;
* saving the answer to the wiki from the message's own button, before any reload, stages a draft that records the stored message,
  holds the answer, and neither the note nor the pages it names; saving the reloaded answer from its button leaves that same draft.
* a question whose retrieved pages were all read gets the reply alone: no note in the stream, the store or the page.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_wiki_quick_lane_unread_pages_chrome_e2e.py
"""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

import pytest

from tests.support.chrome_evidence_sheet import check_evidence_sheet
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
from tests.support.wiki_chrome_turns import (
    UI_WAIT_SEC,
    as_dict,
    call,
    delete_wiki_concepts,
    save_reply_to_wiki,
    stored_assistant_message,
)

# A library far past the page window. Only the first pages are kept in the register the question names, and the register id is a term
# no other page holds: whatever order the query ranks in, the pages it retrieves are the register's, more than the answer can hold.
_PAGE_COUNT = 22
_REGISTER_PAGES = 7
_TURN_TIMEOUT_SEC = 90.0

_NOTE_TITLE = "Retrieved pages not read"
_NOTE_LINE_RE = re.compile(r"Read (\d+) of (\d+) retrieved pages\. Not read: (.+)")
_QUESTION = "How many herds are kept in herd register {register}?"
_LANE = "wiki_knowledge"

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


def _scripted_model(_request: ChatRequest) -> Reply:
    """Any helper call the chat makes (a title, say) gets a short answer; the lane makes none."""
    return Reply(text="ok")


def _route_models_to(monkeypatch: pytest.MonkeyPatch, endpoint: ScriptedOpenAIEndpoint) -> None:
    """The provider seeding reads these keys of the process environment: the default models become the scripted route."""
    for prefix in ("BASIC", "LITE"):
        monkeypatch.setenv(f"{prefix}_BASE_URL", endpoint.base_url)
        monkeypatch.setenv(f"{prefix}_MODEL", f"scripted/{MODEL_ID}")
        monkeypatch.setenv(f"{prefix}_API_KEY", "scripted-key")


def _seed_pages(
    api_url: str,
    agent_id: str,
    register: str,
    codes: dict[str, str],
    page_count: int = _PAGE_COUNT,
    register_count: int = _REGISTER_PAGES,
) -> frozenset[str]:
    """Publish one page per herd through the real apply route, recording each page's code in `codes` as the page is written.

    The caller removes what `codes` holds, so a failure partway through still leaves every written page to be removed. Returns the
    names of the pages kept in the asked register.
    """
    run = uuid.uuid4().hex[:6]
    in_register: set[str] = set()
    for number in range(1, page_count + 1):
        # Already in the form the vault files a page under, so the name the note lists is the name seeded here. The run token is in
        # the name only, not in the register: the register id is the term the question asks, and every page must not match it. The
        # vector index is one collection for the whole runtime and its removal matches by name, so the token keeps the removal to
        # this run's pages.
        name = f"herd-{run}-{number:02d}"
        page_register = register if number <= register_count else uuid.uuid4().hex[:6]
        code = f"HC-{uuid.uuid4().hex[:8].upper()}"
        applied = as_dict(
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
        codes[name] = code
        assert applied.get("staged_for_review") is False, f"{name} waits for a review, so no query can retrieve it: {applied}"
        if page_register == register:
            in_register.add(name)
    return frozenset(in_register)


def _read_pages(answer: str, codes: dict[str, str]) -> dict[str, str]:
    """The pages whose code the answer text holds: the ones the query read."""
    return {name: code for name, code in codes.items() if code in answer}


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
        read, named = self._check_note_text(content, reply)
        self._check_note_on_page(client, page, named, "live")
        stored_id, stored_text = stored_assistant_message(self.api_url, self.chat_id)
        assert stored_text == content, "the server stored another text than the page shows"
        # The save runs on the streamed reply, which the page still names by its request id; the draft must record the stored row.
        before = self._save_and_check(client, page, stored_id, content, named)
        reload_mcp_page(client, page)
        self._check_note_on_page(client, page, named, "reloaded")
        # The reloaded reply names the stored row, so its save meets the draft staged above and must leave the same one.
        after = self._save_and_check(client, page, stored_id, content, named)
        assert after == before, f"the save after a reload staged another draft: before {before}, after {after}"
        check_evidence_sheet(client, page, pages=read, source_count=int(str(reply["sourceCount"])), timeout_sec=UI_WAIT_SEC)

    def _check_note_text(self, content: str, reply: dict[str, object]) -> tuple[int, list[str]]:
        """The reply is the page text, then the note; returns the number of pages read and the page names the note lists."""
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
        return read, named

    def _check_note_on_page(self, client: ChromeMcpClient, page: McpPage, named: list[str], stage: str) -> None:
        drawn = wait_for_state(client, page, call(_NOTE_ON_PAGE_JS, _NOTE_TITLE), timeout_sec=UI_WAIT_SEC)
        print(f"E2E_WIKI_LANE_NOTE_ON_PAGE[{stage}]: {json.dumps(drawn, ensure_ascii=False)}", flush=True)
        assert not drawn["crashed"], f"the page showed its error screen instead of the reply: {drawn}"
        assert drawn["headingTag"] == "H2", f"the note title is not drawn as a level-2 heading: {drawn}"
        line = str(drawn["line"])
        assert line.startswith("Read ") and all(f"[[{name}]]" in line for name in named), drawn

    def _save_and_check(
        self, client: ChromeMcpClient, page: McpPage, stored_id: str, content: str, named: list[str]
    ) -> list[tuple[int, str]]:
        """Press the message's own save button and its confirm: the one draft records the stored row, holds the answer, and holds
        neither the note nor the pages it names."""
        drafts = save_reply_to_wiki(client, page, self.api_url, self.agent_id, stored_id)
        assert len(drafts) == 1, f"one reply should stage one draft, the save staged {drafts}"
        draft = drafts[0][1]
        read_codes = _read_pages(content, self.codes).values()
        assert read_codes and all(code in draft for code in read_codes), f"the draft lacks the answer: {draft!r}"
        assert _NOTE_TITLE not in draft and "Not read:" not in draft, f"the note reached the draft: {draft!r}"
        assert not any(f"[[{name}]]" in draft for name in named), f"a page the note named reached the draft: {draft!r}"
        return drafts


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
        drawn = wait_for_state(client, page, call(_REPLY_ON_PAGE_JS, _NOTE_TITLE), timeout_sec=UI_WAIT_SEC)
        assert not drawn["crashed"], f"the page showed its error screen instead of the reply: {drawn}"
        assert drawn["hasNote"] is False, f"the page draws a note under the reply: {drawn}"
        _, stored_text = stored_assistant_message(self.api_url, self.chat_id)
        assert stored_text == content, "the server stored another text than the page shows"


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="STANDARD", private_reason="global_write_non_namespace"
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_quick_lane_answer_names_the_retrieved_pages_it_did_not_read(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """22 pages, a counting question from the real composer: the reply ends with the note, the saved draft has none."""
    endpoint = ScriptedOpenAIEndpoint(_scripted_model)
    try:
        _route_models_to(monkeypatch, endpoint)
        api_url = get_e2e_api_url()
        agent_id = setup_auto_approving_agent(e2e_resource_ledger, "Answer from the wiki.", ("wiki",))
        probe = new_agent_chat(tmp_path, e2e_resource_ledger, "wikilane", agent_id)

        register = uuid.uuid4().hex[:6]
        codes: dict[str, str] = {}
        request.addfinalizer(lambda: delete_wiki_concepts(api_url, agent_id, codes))
        register_pages = _seed_pages(api_url, agent_id, register, codes)
        question = _QUESTION.format(register=register)

        turn = _LaneTurn(api_url, agent_id, probe.chat_id, codes, register_pages)
        drive_chat_turn(get_e2e_ui_url(), probe, question, invoke_skill=False, before_send=agent_bound(agent_id), while_open=turn)
        agent_calls = [sent for sent in endpoint.requests if sent.tool_names]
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
    tmp_path: Path,
    e2e_resource_ledger: E2EResourceLedger,
    monkeypatch: pytest.MonkeyPatch,
    pages: int,
    request: pytest.FixtureRequest,
) -> None:
    """Every retrieved page read, at two pages and at the budget of three: the reply is the page text alone, no model called."""
    endpoint = ScriptedOpenAIEndpoint(_scripted_model)
    try:
        _route_models_to(monkeypatch, endpoint)
        api_url = get_e2e_api_url()
        agent_id = setup_auto_approving_agent(e2e_resource_ledger, "Answer from the wiki.", ("wiki",))
        probe = new_agent_chat(tmp_path, e2e_resource_ledger, "wikilaneall", agent_id)

        register = uuid.uuid4().hex[:6]
        codes: dict[str, str] = {}
        request.addfinalizer(lambda: delete_wiki_concepts(api_url, agent_id, codes))
        _seed_pages(api_url, agent_id, register, codes, page_count=pages, register_count=pages)
        question = _QUESTION.format(register=register)

        turn = _AllReadTurn(api_url, probe.chat_id, codes)
        drive_chat_turn(get_e2e_ui_url(), probe, question, invoke_skill=False, before_send=agent_bound(agent_id), while_open=turn)
        agent_calls = [sent for sent in endpoint.requests if sent.tool_names]
        assert not agent_calls, f"the lane answered, yet {len(agent_calls)} agent request(s) reached the model"
    finally:
        endpoint.close()
