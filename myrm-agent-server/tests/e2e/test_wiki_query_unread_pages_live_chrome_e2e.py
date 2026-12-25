"""Chrome LIVE E2E: a list kept across more pages than one wiki query reads is still answered in full.

One wiki query reads at most three of the pages it retrieves. The others used to drop out without a word, so a model asked for a
value kept once per page listed the three it saw and presented them as the whole list. The tool result now names the pages that
were retrieved but not read. Nothing between the composer and the answer is stubbed: the real composer sends the turn to the real
server, a real model calls the real wiki tool against a real vault, and the page draws the reply.

Contract asserted:

* five pages, each holding one budget code that exists nowhere else, are retrieved by one question while the engine reads fewer
  of them, and the answer a person reads on the settings route is the page text alone: the note names pages for the model and
  never reaches that text;
* a real model asked from the composer for every budget code calls the wiki query tool, and its reply carries all five codes,
  so it did not stop at the pages the first query read. The agent may run no commands and read no files, so the pages reach the
  model through the wiki alone.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_wiki_query_unread_pages_live_chrome_e2e.py
"""

from __future__ import annotations

import sys
import time
import uuid
from pathlib import Path

import pytest

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.mcp_ui import McpChatSession  # noqa: E402

from tests.support.chrome_mcp_e2e import (  # noqa: E402
    composer,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    open_mcp_page,
    prepare_e2e_ui_session,
    wait_e2e_provider_ready,
    warm_ui_route,
)
from tests.support.e2e_lite_model_pin import pin_lite_model_for_e2e  # noqa: E402
from tests.support.e2e_provider_seed import seed_live_e2e_providers  # noqa: E402

_DEPARTMENTS = ("Atlas", "Borealis", "Cinder", "Delta", "Ember")
_INDEX_WAIT_SEC = 60.0
_TURN_TIMEOUT_SEC = 360.0

# The heading of the note the tool result carries for the pages a query retrieved but did not read.
_UNREAD_NOTE_HEADING = "Retrieved pages not read"

_QUESTION = (
    "Use my wiki: the pages of budget register {suffix} each give one department's budget code. "
    "List the budget code of every department in that register, one line per department as name: code, and nothing else."
)


def _create_wiki_agent(api_url: str, suffix: str) -> str:
    """An agent with the wiki as its only builtin tool (the default profile mounts none of them) that runs no commands and reads
    no files.

    The shell and the file tools are mounted in every agent-mode chat, and a model that has not found the other pages through the
    wiki may reach for them. A command waits for the user's approval, so the turn would stop at an approval card with no reply to
    read; a file read would hand over a page straight from disk. Denying the permissions hands the model its refusal at once and
    the turn goes on.
    """
    created = http_json(
        "POST",
        f"{api_url}/api/v1/user-agents",
        body={
            "name": f"Wiki Query Coverage {suffix}",
            "description": "Wiki query coverage live E2E agent",
            "enabled_builtin_tools": ["wiki"],
            "security_overrides": {"permissions": {"code_interpreter": "deny", "file_read": "deny"}},
        },
    )
    data = created.get("data") if isinstance(created, dict) else None
    assert isinstance(data, dict) and data.get("id"), f"the agent was not created: {created}"
    return str(data["id"])


def _create_chat(api_url: str, chat_id: str, agent_id: str) -> None:
    created = http_json(
        "POST",
        f"{api_url}/api/v1/chats/",
        body={
            "chat_id": chat_id,
            "title": "Wiki query coverage live E2E",
            "agent_id": agent_id,
            "action_mode": "agent",
            "messages": [],
        },
    )
    assert isinstance(created, dict) and created.get("success") is True, f"the chat was not created: {created}"


def _seed_budget_pages(api_url: str, agent_id: str, suffix: str) -> dict[str, str]:
    """Publish one page per department through the real apply route; returns each page name with the code only it holds."""
    codes: dict[str, str] = {}
    for department in _DEPARTMENTS:
        name = f"Budget {suffix} {department}"
        code = f"BC-{uuid.uuid4().hex[:8].upper()}"
        applied = http_json(
            "POST",
            f"{api_url}/api/v1/wiki/apply?agent_id={agent_id}&caller=settings",
            body={
                "op": "create_note",
                "concept_name": name,
                "body": f"The {department} department's budget code in budget register {suffix} is {code}.",
                "page_type": "entity",
            },
        )
        assert isinstance(applied, dict) and applied.get("success") is True, f"{name} was not written: {applied}"
        assert applied.get("staged_for_review") is False, f"{name} waits for a review, so no query can retrieve it: {applied}"
        codes[name] = code
    return codes


def _settings_answer(api_url: str, agent_id: str, question: str, *, retrieved: int) -> dict[str, object]:
    """What the settings query route returns once the vault index holds every page: the route a person reads."""
    deadline = time.monotonic() + _INDEX_WAIT_SEC
    last: object = None
    while time.monotonic() < deadline:
        last = http_json("POST", f"{api_url}/api/v1/wiki/query?agent_id={agent_id}", body={"question": question})
        related = last.get("related_articles") if isinstance(last, dict) else None
        if isinstance(related, list) and len(related) >= retrieved:
            assert isinstance(last, dict)
            return last
        time.sleep(2.0)
    pytest.fail(f"the settings query never retrieved {retrieved} pages within {_INDEX_WAIT_SEC}s: {last}")


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.asyncio
async def test_a_list_kept_across_more_pages_than_one_query_reads_is_answered_in_full() -> None:
    """Five one-code pages, a real model and the real composer: the reply carries every code, the settings answer no note."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    seed_live_e2e_providers(api_url)
    assert wait_e2e_provider_ready(timeout_sec=90.0), "providers are not ready: run through ./myrm-dev test -m chrome_e2e"

    suffix = uuid.uuid4().hex[:6]
    agent_id = _create_wiki_agent(api_url, suffix)
    chat_id = f"e2ewikicov{suffix}"
    _create_chat(api_url, chat_id, agent_id)
    codes = _seed_budget_pages(api_url, agent_id, suffix)
    question = _QUESTION.format(suffix=suffix)

    # The scenario is real only when the query retrieves every page yet reads fewer of them: that gap is what the note names.
    settings_answer = _settings_answer(api_url, agent_id, question, retrieved=len(codes))
    snippets = settings_answer.get("source_snippets")
    assert isinstance(snippets, list), settings_answer
    read_pages = {str(snippet.get("path")) for snippet in snippets if isinstance(snippet, dict)}
    assert 0 < len(read_pages) < len(codes), f"the query read {len(read_pages)} of {len(codes)} pages: {settings_answer}"
    assert _UNREAD_NOTE_HEADING not in str(settings_answer["answer"]), (
        f"the model-facing note leaked into the answer a person reads: {settings_answer['answer']!r}"
    )

    warm_ui_route(f"/{chat_id}")
    with open_mcp_page(f"{get_e2e_ui_url().rstrip('/')}/{chat_id}", timeout_ms=120_000) as (client, page):
        composer.wait_for_composer(client, page)
        chat = McpChatSession(client, page)
        await pin_lite_model_for_e2e(chat)
        composer.send_live_message(client, page, question)
        answered = composer.wait_for_live_reply(client, page, timeout_sec=_TURN_TIMEOUT_SEC)

    reply = str(answered["reply"])
    tool_names = answered["toolNames"]
    assert isinstance(tool_names, list), answered
    tools = [str(tool) for tool in tool_names]
    print(f"E2E_WIKI_QUERY_COVERAGE_REPLY: reply={reply!r} tools={tools}", flush=True)
    assert any("wiki" in tool for tool in tools), f"the model never queried the wiki: {answered}"
    missing = [name for name, code in codes.items() if code.lower() not in reply.lower()]
    assert not missing, f"the reply leaves out the codes of {missing}, so the list was presented as complete: {answered}"
