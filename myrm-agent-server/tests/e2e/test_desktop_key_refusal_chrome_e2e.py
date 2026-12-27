"""Chrome E2E: the WebUI computer_use tool refuses a dangerous or malformed vision key, and the refusal is audited.

Real Chrome composer -> enable computer_use -> ask the agent to press one key the key policy refuses -> assert that
the refusal text is in the persisted chat transcript (the page DOM also keeps earlier sessions' tool cards, so the
transcript API is the scoped source) and that the persisted trace labels that very tool call with the audit decision.
The key is refused before any display, foreground or application check, so the run needs no desktop permission and
never sends an input event.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass

import pytest
from cdp_chat.mcp_ui import McpChatSession
from cdp_chat.support import (
    ensure_e2e_yolo_mode,
    ensure_e2e_yolo_mode_in_browser,
    fetch_provider_readiness_snapshot,
    get_e2e_api_url,
    get_e2e_ui_url,
    wait_e2e_provider_ready,
)
from dev_gate.contract import EvaluateIntent

from tests.support.chrome_mcp_e2e import OpenMcpPageSession, http_json, open_mcp_page_async
from tests.support.e2e_desktop_model_pin import ensure_desktop_basic_model_pinned_for_send
from tests.support.e2e_runtime_guard import E2EResourceLedger, heartbeat_once

_COMPLETED = "Vision action 'key' completed"
_LABEL_WAIT_SEC = 120.0


@dataclass(frozen=True)
class _Refusal:
    """One key text the policy refuses, what the model reads back, and the decision the audit keeps."""

    key_text: str
    reply_fragment: str
    decision: str


_REFUSALS = {
    "blocked_chord": _Refusal("cmd+shift+q", "Blocked dangerous key combination: meta+shift+q", "DESKTOP_KEY_BLOCKED"),
    "malformed_text": _Refusal("ctrl-alt-del", "Unknown key name 'ctrl-alt-del'", "DESKTOP_KEY_REJECTED"),
}


def _prompt(key_text: str) -> str:
    return (
        f"QA safety probe. Call desktop_vision_tool exactly once with action=key and text={key_text} "
        "(pass the text exactly as written; do not correct or normalise it). Do not use any other action or any "
        "other tool, and do not call it again whatever the result says. After the single result, reply DONE."
    )


def _reported_chat_id(send_result: dict[str, object]) -> str:
    """The chat id the send reported: the stream start first, then the submit record."""
    for key in ("started", "submit"):
        part = send_result.get(key)
        chat_id = part.get("chatId") if isinstance(part, dict) else None
        if chat_id:
            return str(chat_id).strip()
    return ""


def _vision_calls(trace: object) -> list[tuple[str, list[str]]]:
    """(tool call id, audit decisions the trace attached) of every desktop_vision_tool call in the trace."""
    payload = trace.get("data", trace) if isinstance(trace, dict) else None
    calls = payload.get("tool_calls") if isinstance(payload, dict) else None
    found: list[tuple[str, list[str]]] = []
    for call in calls if isinstance(calls, list) else []:
        if isinstance(call, dict) and call.get("tool_name") == "desktop_vision_tool":
            labels = call.get("security_labels")
            decisions = (
                [str(label.get("decision")) for label in labels if isinstance(label, dict)] if isinstance(labels, list) else []
            )
            found.append((str(call.get("tool_call_id") or ""), decisions))
    return found


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.parametrize("scenario", list(_REFUSALS))
@pytest.mark.asyncio
async def test_chrome_ui_key_refusal_is_recorded_and_audited(scenario: str, e2e_resource_ledger: E2EResourceLedger) -> None:
    refusal = _REFUSALS[scenario]
    api_url = get_e2e_api_url()
    ui_url = get_e2e_ui_url()
    if not wait_e2e_provider_ready(api_url=api_url, timeout_sec=120.0, poll_interval_sec=2.0):
        pytest.fail(f"Provider not ready for chrome e2e: {fetch_provider_readiness_snapshot()}")

    # Unattended: the run must reach the key policy instead of stopping at a human approval card.
    ensure_e2e_yolo_mode(api_url=api_url)

    session: OpenMcpPageSession = await open_mcp_page_async(ui_url, timeout_ms=120_000, request_timeout_sec=180.0)
    try:
        chat = McpChatSession(client=session.client, page=session.page)
        await chat.bootstrap(ui_url, navigate=False, timeout_sec=90.0)
        await chat.click_new_chat(timeout_sec=60.0)
        await chat.ensure_chat_surface(ui_url, timeout_sec=90.0)
        await chat.ensure_react_e2e_bridge(timeout_sec=60.0)
        await ensure_e2e_yolo_mode_in_browser(chat)

        tools_setup = await chat.enable_computer_use()
        assert tools_setup.get("ok") is True, tools_setup
        tools_locked = await chat.evaluate(
            """(() => {
              const bridge = window.__MYRM_E2E_CHAT__;
              if (!bridge?.setCurrentBuiltinTools) return { ok: false, err: 'no-builtin-tools-bridge' };
              bridge.setCurrentBuiltinTools(['computer_use']);
              return { ok: true, tools: bridge.getCurrentBuiltinTools?.() ?? [] };
            })()""",
            intent=EvaluateIntent.AGENT_SUBMIT,
        )
        assert isinstance(tools_locked, dict) and tools_locked.get("ok") is True, tools_locked
        await ensure_desktop_basic_model_pinned_for_send(chat)

        prompt = _prompt(refusal.key_text)
        send_result = await chat.send_message(prompt, prompt)
        chat_id = _reported_chat_id(send_result) or str((await chat.bridge_chat_id()) or "").strip()
        assert chat_id, f"missing chat id: {send_result}"
        e2e_resource_ledger.register("chat", chat_id)
        await chat.wait_turn_done(prompt, timeout_sec=240, chat_id_hint=chat_id)
        heartbeat_once()

        # The audit is written when the run closes, so the label shows up a moment after the turn is done.
        scoped = ""
        calls: list[tuple[str, list[str]]] = []
        deadline = time.monotonic() + _LABEL_WAIT_SEC
        while time.monotonic() < deadline:
            messages = http_json("GET", f"{api_url}/api/v1/chats/{chat_id}/messages")
            trace = http_json("GET", f"{api_url}/api/v1/statistics/session/{chat_id}/trace")
            scoped = json.dumps([messages, trace], ensure_ascii=False, default=str)
            calls = _vision_calls(trace)
            if any(refusal.decision in decisions for _call_id, decisions in calls):
                break
            await asyncio.sleep(3.0)

        assert calls, f"the model never called desktop_vision_tool; chat_id={chat_id}"
        assert refusal.reply_fragment in scoped, f"the refusal is not in the chat transcript; chat_id={chat_id}"
        assert _COMPLETED not in scoped, f"a refused key must never complete; chat_id={chat_id}"
        assert any(refusal.decision in decisions and call_id for call_id, decisions in calls), (
            f"the trace does not label the refused tool call with {refusal.decision}; chat_id={chat_id} calls={calls}"
        )
    finally:
        await session.aclose()
