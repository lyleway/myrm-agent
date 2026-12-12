"""Chrome LIVE E2E: a clipped page is compiled and answered from, and a page nothing can be read from leaves nothing behind.

Nothing between the browser extension's contract and the answer is stubbed: the clips go in through the multipart route the
extension posts to, a real model compiles the accepted page into drafts the user approves, and the real composer sends a
request to the real server, where a real model looks the approved page up with the wiki tool and the page draws the tool
card and the reply.

Contract asserted:

* a shell that never rendered and a navigation portal, both clipped asking for a compile, end their jobs ``failed`` with their
  reason and leave neither a raw file nor a queue entry, so the vault holds nothing the model could be answered from;
* an article clipped between a menu and a footer is written, compiled by the model into a draft, approved the way the wiki
  settings page does, retrieved by the settings query route, and a request sent from the composer for the one code only that
  article holds makes the model call the wiki tool and answer with it.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_wiki_clip_live_chrome_e2e.py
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
from tests.support.wiki_clip_e2e import (  # noqa: E402
    article_html,
    assert_unreadable_pages_leave_nothing,
    clip_page,
    counter,
    queue_stats,
    raw_file_count,
    wiki_stats,
)

_COMPILE_TIMEOUT_SEC = 300.0
_INDEX_WAIT_SEC = 45.0
_TURN_TIMEOUT_SEC = 180.0

_WIKI_TOOL = "wiki_query_tool"
_SETTINGS_QUESTION = "What is the calibration code of the main telescope in logbook {suffix}?"
# Worded as an instruction on purpose: the chat answers a plain wiki question from its zero-LLM knowledge lane, and an
# instruction is what reaches the model and its wiki tool.
_REQUEST = "Run a wiki lookup for logbook {suffix} and reply with the calibration code of the main telescope, nothing else."


def _create_wiki_agent(api_url: str, suffix: str) -> str:
    """An agent with the wiki as its only builtin tool (the default profile mounts none of them)."""
    created = http_json(
        "POST",
        f"{api_url}/api/v1/user-agents",
        body={
            "name": f"Wiki Clip Gate {suffix}",
            "description": "Wiki clip gate live E2E agent",
            "enabled_builtin_tools": ["wiki"],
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
            "title": "Wiki clip gate live E2E",
            "agent_id": agent_id,
            "action_mode": "agent",
            "messages": [],
        },
    )
    assert isinstance(created, dict) and created.get("success") is True, f"the chat was not created: {created}"


def _pending_drafts(api_url: str, agent_id: str) -> list[dict[str, object]]:
    payload = http_json("GET", f"{api_url}/api/v1/wiki/pending?agent_id={agent_id}")
    drafts = payload.get("pending_edits") if isinstance(payload, dict) else None
    assert isinstance(drafts, list), f"the pending drafts were not listed: {payload}"
    return [draft for draft in drafts if isinstance(draft, dict)]


def _publish_compiled_pages(api_url: str, agent_id: str) -> None:
    """The real model compiles the accepted clip into drafts; approving them, as the wiki settings page does, publishes the pages.

    A vault that requires approval stages every page the compile writes, and none of them reaches the wiki, so none can be
    retrieved, until the user approves it.
    """
    deadline = time.monotonic() + _COMPILE_TIMEOUT_SEC
    queue: dict[str, object] = {}
    drafts: list[dict[str, object]] = []
    while time.monotonic() < deadline:
        queue = queue_stats(api_url, agent_id)
        assert counter(queue, "failed") == 0, f"the compile of the clip failed: {queue}"
        drafts = _pending_drafts(api_url, agent_id)
        if counter(queue, "pending") + counter(queue, "processing") == 0 and drafts:
            break
        time.sleep(3.0)
    else:
        pytest.fail(f"the clip was not compiled into a draft within {_COMPILE_TIMEOUT_SEC}s: queue={queue}")

    for draft in drafts:
        approved = http_json("POST", f"{api_url}/api/v1/wiki/pending/{draft['id']}/approve?agent_id={agent_id}")
        assert isinstance(approved, dict) and approved.get("success") is True, f"draft {draft['id']} was not approved: {approved}"
    assert counter(wiki_stats(api_url, agent_id), "total_concepts") > 0, "approving the drafts published no page"


def _wait_for_retrievable_page(api_url: str, agent_id: str, question: str) -> None:
    """The settings query route retrieves the compiled page once the vault index holds it: the page a person would read."""
    deadline = time.monotonic() + _INDEX_WAIT_SEC
    last: object = None
    while time.monotonic() < deadline:
        last = http_json("POST", f"{api_url}/api/v1/wiki/query?agent_id={agent_id}", body={"question": question})
        related = last.get("related_articles") if isinstance(last, dict) else None
        if isinstance(related, list) and related:
            return
        time.sleep(2.0)
    pytest.fail(f"the settings query retrieved no page within {_INDEX_WAIT_SEC}s: {last}")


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
async def test_a_clipped_page_is_answered_from_and_unreadable_pages_leave_nothing() -> None:
    """Real clips, a real model compiling them and the real composer: the readable page is answered from, the unreadable ones left nothing."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    seed_live_e2e_providers(api_url)
    assert wait_e2e_provider_ready(timeout_sec=90.0), "providers are not ready: run through ./myrm-dev test -m chrome_e2e"

    suffix = uuid.uuid4().hex[:6]
    code = f"QK-{uuid.uuid4().hex[:8].upper()}"
    agent_id = _create_wiki_agent(api_url, suffix)
    chat_id = f"e2ewikiclip{suffix}"
    _create_chat(api_url, chat_id, agent_id)

    # The refused clips asked for a compile and left neither a raw file nor a queue entry, so the only page the model can
    # ever be answered from is the one the readable clip below writes.
    assert_unreadable_pages_leave_nothing(api_url, suffix, agent_id)
    raw_before = raw_file_count(api_url, agent_id)
    article = clip_page(
        api_url,
        f"https://example.com/e2e-logbook-{suffix}",
        title=f"Observatory logbook {suffix}",
        html=article_html(f"The calibration code of the main telescope in logbook {suffix} is {code}."),
        queue_compile=True,
        agent_id=agent_id,
    )
    assert article.get("state") == "succeeded", article
    assert article.get("written") is True, article
    assert raw_file_count(api_url, agent_id) == raw_before + 1

    _publish_compiled_pages(api_url, agent_id)
    _wait_for_retrievable_page(api_url, agent_id, _SETTINGS_QUESTION.format(suffix=suffix))

    warm_ui_route(f"/{chat_id}")
    with open_mcp_page(f"{get_e2e_ui_url().rstrip('/')}/{chat_id}", timeout_ms=120_000) as (client, page):
        composer.wait_for_composer(client, page)
        chat = McpChatSession(client, page)
        await pin_lite_model_for_e2e(chat)
        composer.send_live_message(client, page, _REQUEST.format(suffix=suffix))
        answered = composer.wait_for_live_reply(client, page, timeout_sec=_TURN_TIMEOUT_SEC)

    reply = str(answered["reply"])
    tool_names = answered["toolNames"]
    print(f"E2E_WIKI_CLIP_GATE_REPLY: code={code} tools={tool_names} reply_head={reply[:200]!r}", flush=True)
    assert isinstance(tool_names, list) and _WIKI_TOOL in tool_names, (
        f"the model never looked the clipped page up with the wiki tool: {answered}"
    )
    assert code.lower() in reply.lower(), f"the answer does not carry the code of the clipped page: {answered}"
