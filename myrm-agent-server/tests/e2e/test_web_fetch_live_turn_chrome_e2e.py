"""Chrome E2E (Lane-C): a real model reads a live page through web_fetch_tool in the WebUI.

The turn is checked from the model's side to the stored result: the urls and reason the model sent (as the progress
step records them), the citation sources stored on the assistant message, and the reply itself.
"""

from __future__ import annotations

import json
import sys
import time
import uuid
from pathlib import Path

import pytest

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.support import (  # noqa: E402
    get_e2e_api_url,
    snapshot_backend_log_offset,
    wait_e2e_provider_ready,
)

from tests.support.chrome_mcp_e2e import (  # noqa: E402
    ChromeMcpClient,
    McpPage,
    get_e2e_ui_url,
    http_json,
    prepare_e2e_ui_session,
    wait_for_state,
)
from tests.support.chrome_skill_hooks_composer import drive_chat_turn  # noqa: E402
from tests.support.chrome_skill_hooks_live_e2e import SkillChat  # noqa: E402
from tests.support.chrome_skill_hooks_observe import completed_assistant_replies, stored_messages  # noqa: E402
from tests.support.e2e_provider_seed import seed_live_e2e_providers  # noqa: E402
from tests.support.e2e_runtime_guard import E2EResourceLedger  # noqa: E402

_LIVE_FETCH_PROMPT = (
    "请务必调用 web_fetch_tool 读取 https://example.com/ 的页面标题与正文，"
    "并用中文一句话总结页面内容（回复中请保留原文标题 Example Domain）。"
)

_AGENT_BOUND_JS = """((agentId) => {
  const bound = window.__myrmChatStore?.getState?.()?.agentConfig?.agentId ?? null;
  return { ready: bound === agentId, bound };
})"""


def _completed_web_fetch_steps(chat_id: str, api_url: str) -> list[dict[str, object]]:
    """The web_fetch progress steps of the chat's completed assistant turns, errors excluded."""
    steps: list[dict[str, object]] = []
    for message in stored_messages(chat_id, api_url):
        if message.get("role") != "assistant":
            continue
        metadata = message.get("metadata")
        if not isinstance(metadata, dict) or metadata.get("completionStatus") != "complete":
            continue
        recorded = metadata.get("progressSteps")
        if not isinstance(recorded, list):
            continue
        for step in recorded:
            if not isinstance(step, dict):
                continue
            key = step.get("step_key")
            if isinstance(key, str) and "web_fetch" in key and not key.endswith("_error"):
                steps.append(step)
    return steps


def _wait_live_web_fetch_turn(chat_id: str, api_url: str, *, timeout_sec: float) -> tuple[list[dict[str, object]], str]:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        steps = _completed_web_fetch_steps(chat_id, api_url)
        replies = completed_assistant_replies(stored_messages(chat_id, api_url))
        if steps and replies:
            return steps, replies[-1]
        time.sleep(2.0)
    raise AssertionError(
        f"no completed web_fetch_tool turn within {timeout_sec}s; messages={stored_messages(chat_id, api_url)!r}"
    )


def _stored_source_urls(chat_id: str, api_url: str) -> list[str]:
    """URLs of the citation sources stored on the chat's assistant messages."""
    urls: list[str] = []
    for message in stored_messages(chat_id, api_url):
        metadata = message.get("metadata") if message.get("role") == "assistant" else None
        sources = metadata.get("sources") if isinstance(metadata, dict) else None
        for source in sources if isinstance(sources, list) else []:
            if isinstance(source, dict) and isinstance(source.get("url"), str):
                urls.append(source["url"])
    return urls


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_web_fetch_live_agent_turn_reads_real_page(
    tmp_path: Path,
    e2e_resource_ledger: E2EResourceLedger,
) -> None:
    """Lane-C: real LLM in WebUI reads https://example.com/ through web_fetch_tool, whole page in, sources stored."""
    api_url = get_e2e_api_url()
    ui_url = get_e2e_ui_url()
    prepare_e2e_ui_session(api_url)
    seed_live_e2e_providers(api_url)
    if not wait_e2e_provider_ready(timeout_sec=90.0):
        pytest.fail("Provider not ready — run ./myrm-dev ready --chrome")

    suffix = uuid.uuid4().hex[:8]
    created = http_json(
        "POST",
        f"{api_url}/api/v1/user-agents",
        body={
            "name": f"WebFetch Lane-C E2E {suffix}",
            "description": "Lane-C probe: agent fetches a live URL via web_fetch_tool",
            "system_prompt": "You are a helpful assistant. Always use web_fetch_tool when asked to fetch a URL.",
            "skill_ids": [],
            "mcp_ids": [],
            "enabled_builtin_tools": [],
        },
    )
    assert isinstance(created, dict), created
    created_data = created.get("data")
    agent_id = created_data.get("id") if isinstance(created_data, dict) else created.get("id")
    assert isinstance(agent_id, str) and agent_id, created
    e2e_resource_ledger.register("agent", agent_id)

    chat_id = f"e2ewf{suffix}"
    created_chat = http_json(
        "POST",
        f"{api_url}/api/v1/chats/",
        body={
            "chat_id": chat_id,
            "title": "WebFetch Lane-C E2E",
            "agent_id": agent_id,
            "action_mode": "agent",
            "messages": [],
        },
    )
    assert isinstance(created_chat, dict) and created_chat.get("success") is True, created_chat
    e2e_resource_ledger.register("chat", chat_id)

    probe = SkillChat(
        skill_name="web-fetch-live",
        agent_id=agent_id,
        chat_id=chat_id,
        out=tmp_path,
        log_offset=snapshot_backend_log_offset(api_url),
    )
    chat_url = f"{ui_url.rstrip('/')}{probe.ui_path}"

    def agent_bound(client: ChromeMcpClient, page: McpPage) -> None:
        applied = wait_for_state(
            client,
            page,
            f"({_AGENT_BOUND_JS})({json.dumps(agent_id)})",
            timeout_sec=90.0,
            page_url=chat_url,
        )
        assert applied.get("ready") is True, applied

    drive_chat_turn(ui_url, probe, _LIVE_FETCH_PROMPT, invoke_skill=False, before_send=agent_bound)

    steps, reply = _wait_live_web_fetch_turn(chat_id, api_url, timeout_sec=300.0)
    step = steps[0]
    print(f"E2E_WEB_FETCH_STEP[{chat_id}]: {json.dumps(step, ensure_ascii=False)[:600]}", flush=True)
    print(f"E2E_WEB_FETCH_REPLY[{chat_id}]: {reply[:400]}", flush=True)
    assert "example domain" in reply.lower(), f"expected Example Domain in reply, got: {reply!r}"

    # The progress step keeps the call's arguments as the card shows them: one entry per url, and the reason.
    assert step.get("tool_name") == "web_fetch_tool", f"unexpected web_fetch step: {step!r}"
    items = step.get("items")
    assert isinstance(items, list) and 1 <= len(items) <= 5, f"web_fetch_tool step lists no 1-5 urls: {step!r}"
    assert any(isinstance(item, dict) and "example.com" in str(item.get("url")) for item in items), step
    reason = step.get("reason")
    assert isinstance(reason, str) and reason.strip(), f"web_fetch_tool call recorded no reason: {step!r}"

    source_urls = _stored_source_urls(chat_id, api_url)
    print(f"E2E_WEB_FETCH_SOURCES[{chat_id}]: {source_urls}", flush=True)
    assert any("example.com" in url for url in source_urls), f"fetched page not stored as a source: {source_urls}"
