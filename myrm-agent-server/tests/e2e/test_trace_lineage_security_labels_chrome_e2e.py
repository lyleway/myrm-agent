"""Chrome E2E: Tool-Call Instruction Lineage + 步骤级安全标签传播.

Prerequisites:
  ./myrm-dev ready --chrome
  WebUI default model configured (E2E Chrome profile DB)

Covers item#2 front-end chain end to end with a real LLM turn that invokes a
shell tool through the UI:

  T1 - A real chat turn triggers a shell tool call through the composer and completes.
  T2 - The execution-trace API returns tool_calls carrying the lineage identifier
       (tool_call_id) that the harness persists, at least one call carrying the
       arguments it ran with (input_data), plus the security_labels array
       when the session audit recorded decisions. The chat export stamps every
       message with a UTC offset at the real time of the turn (a host that wrote
       local time as if it were UTC is off by its offset) and files every tool call
       under a reply the export carries.
  T3 - A viewer in a zone east or west of UTC opens the finished chat anew: the label
       under each message shows that viewer's clock for the stored instant.
  T4 - The performance-diagnostics dialog renders the execution trace and the
       shell tool-call card.
  T5 - "Enter Replay" switches to the replay player; scrubbing to the end shows
       the tool chip attributed to the turn and the inspector renders tool detail,
       and the replay is no longer than the turn itself (a time read in the wrong
       zone stretches it by the zone's offset).

Security-badge rendering itself (DENY/tainted styling) is covered by the
frontend unit tests; this test proves the real end-to-end lineage data path.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from e2e_core.dev_ports import shared_ui_base

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.mcp_ui import McpChatSession  # noqa: E402
from cdp_chat.support import get_e2e_api_url, wait_e2e_provider_ready  # noqa: E402
from cdp_chat.ui import chat_id_from_path, chat_user_message_count  # noqa: E402
from chrome_mcp.client import ChromeMcpClient, McpPage  # noqa: E402
from dev_gate.contract import EvaluateIntent  # noqa: E402

from tests.support.chat_export_times import assert_export_times_and_turns
from tests.support.chat_label_times import SHOWN_LABELS_JS, assert_label_shows_viewer_clock, stored_message_moments
from tests.support.chrome_lineage_trace_probes import (
    ENTER_REPLAY_JS,
    OPEN_DIAGNOSTICS_JS,
    REPLAY_END_STATE_JS,
    trace_dialog_probe_js,
)
from tests.support.chrome_mcp_e2e import emulated_time_zone, http_json
from tests.support.e2e_runtime_guard import E2EResourceLedger, heartbeat_once

BASE_URL = os.getenv("E2E_UI_BASE", shared_ui_base()).rstrip("/")

E2E_PROMPT = (
    "【E2E 血缘测试】只使用终端/命令执行工具（bash tool）执行 pwd 命令，"
    "你必须实际调用该工具获取当前工作目录，禁止跳过工具直接回答。"
    "调用完成后回答必须以 OK 开头，然后原样复述 pwd 的输出路径。"
)
# Real LLM turns are non-deterministic about invoking a tool; budget retries so a
# turn that only talks still yields the lineage data path in a later attempt.
MAX_TURNS = 3

_EAST = "Asia/Shanghai"
_WEST = "America/Los_Angeles"
# The replay spans the turn's own events. The clock of the test and of the server are the same, so the slack only covers the rounding
# of the printed length and the time a stamp and its read are apart.
_REPLAY_SLACK_SEC = 5.0


def _wait_py(predicate, *, timeout_sec: float, what: str):
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(1.0)
    raise AssertionError(f"Timed out waiting for {what}")


def _fetch_trace(api_url: str, chat_id: str) -> dict[str, object]:
    resp = http_json("GET", f"{api_url}/api/v1/statistics/session/{chat_id}/trace")
    data = resp.get("data")
    assert isinstance(data, dict), resp
    return data


async def _run_session(chat: McpChatSession, ledger: E2EResourceLedger) -> tuple[str, str, dict[str, object]]:
    await chat.dismiss_modals()
    path_probe = await chat.evaluate(
        "(() => location.pathname)()",
        intent=EvaluateIntent.SYNC_PROBE,
    )
    if isinstance(path_probe, str) and (path_probe.startswith("/settings") or path_probe.startswith("/login")):
        await chat.cdp("Page.navigate", {"url": f"{BASE_URL}/"})
        await asyncio.sleep(3.0)
        await chat.bootstrap(BASE_URL, timeout_sec=120.0)

    api_url = get_e2e_api_url()

    # T1/T2: real LLM turns may decide not to invoke a tool, so retry the turn
    # until the trace exposes a lineaged tool call or the attempt budget is spent.
    last_trace: dict[str, object] = {}
    for attempt in range(1, MAX_TURNS + 1):
        if attempt > 1:
            await chat.click_new_chat()
            await chat.ensure_chat_surface(BASE_URL)
        send_result = await chat.send_message(E2E_PROMPT, E2E_PROMPT)
        chat_id_hint = str(
            send_result.get("started", {}).get("chatId") or send_result.get("submit", {}).get("chatId") or ""
        ).strip()
        if not chat_id_hint:
            chat_id_hint = str((await chat.bridge_chat_id()) or "").strip() or None
        heartbeat_once()
        after_turn = await chat.wait_turn_done(
            E2E_PROMPT,
            timeout_sec=240,
            chat_id_hint=chat_id_hint,
        )
        chat_id = chat_id_from_path(str(after_turn.get("path") or "")) or chat_id_hint
        assert chat_id, f"Expected chat id after lineage turn: {after_turn}"
        assert chat_user_message_count(chat_id, api_url=api_url) >= 1
        trace = _wait_py(
            lambda cid=chat_id: _fetch_trace(api_url, cid),
            timeout_sec=30.0,
            what=f"execution trace for {chat_id}",
        )
        last_trace = trace
        tool_calls = trace.get("tool_calls")
        if isinstance(tool_calls, list) and tool_calls:
            lineaged = [tc for tc in tool_calls if isinstance(tc, dict) and tc.get("tool_call_id")]
            if lineaged:
                ledger.register("chat", chat_id)
                # The progress step that opens a record carries no arguments; they arrive with the tool_start.
                assert any(isinstance(tc, dict) and tc.get("input_data") for tc in tool_calls), (
                    f"No tool call carries its arguments: {json.dumps(tool_calls, ensure_ascii=False)[:600]}"
                )
                tool_names = [tc.get("tool_name") for tc in tool_calls if isinstance(tc, dict)]
                for tc in tool_calls:
                    if isinstance(tc, dict):
                        labels = tc.get("security_labels")
                        assert labels is None or isinstance(labels, list), f"security_labels must be a list when present: {tc}"
                return (
                    chat_id,
                    api_url,
                    {
                        "tool_names": tool_names,
                        "lineaged": [tc.get("tool_name") for tc in lineaged],
                    },
                )

    raise AssertionError(
        f"No lineaged tool call after {MAX_TURNS} real turns: {json.dumps(last_trace, ensure_ascii=False)[:600]}"
    )


async def _reload_chat(chat: McpChatSession, chat_id: str) -> None:
    """Loads the chat's route anew, so the page shows the stored rows as it does for a reader who opens the chat later."""
    await chat.cdp("Page.navigate", {"url": f"{BASE_URL}/{chat_id}"}, recv_timeout=120.0)
    await chat.ensure_e2e_api_base_binding()
    await chat.wait_shell_ready(timeout_sec=120.0)
    await chat.dismiss_modals()


async def _assert_labels_show_viewer_clock(chat: McpChatSession, moments: list[datetime], zone: str) -> None:
    """The label under each message shows the clock ``zone`` reads at the message's stored instant."""
    state = await _wait_ui_state(chat, SHOWN_LABELS_JS, timeout_sec=90.0)
    assert state["zone"] == zone, state
    shown = state["shown"]
    assert isinstance(shown, list) and len(shown) == len(moments), {"page": state, "stored": [m.isoformat() for m in moments]}
    for item, moment in zip(shown, moments, strict=True):
        assert isinstance(item, dict), state
        assert_label_shows_viewer_clock(str(item["label"]), moment, zone)


async def _open_diagnostics(chat: McpChatSession, chat_id: str) -> None:
    """Opens the performance-diagnostics view of the finished turn."""
    open_diag_js = f"""(async () => {{
      try {{
        localStorage.setItem('myrm.proactive.dismissed.migration-discovery', 'forever');
        localStorage.setItem('myrm_onboarding_complete', 'true');
        localStorage.setItem('myrm_boot_shown', '1');
      }} catch (e) {{}}
      const allButtons = Array.from(document.querySelectorAll('button'));
      const btn = allButtons.find((b) =>
        /性能诊断|耗时与性能诊断|Performance Diagnostics|Diagnostics/i.test(
          (b.getAttribute('aria-label') || '') + ' ' + (b.getAttribute('title') || '') + ' ' + (b.innerText || ''),
        ),
      );
      if (btn) {{
        btn.click();
        btn.dispatchEvent(new MouseEvent('click', {{ bubbles: true, cancelable: true }}));
      }} else {{
        const store = window.__myrmChatStore?.getState?.();
        const msgs = Array.isArray(store?.messages) ? store.messages : [];
        const lastAssistant = msgs.slice().reverse().find((m) => m?.role === 'assistant');
        if (lastAssistant?.messageId && store?.setActiveSessionAnalyticsMessageId) {{
          store.setActiveSessionAnalyticsMessageId(lastAssistant.messageId);
        }}
        if (store?.setActiveSessionAnalyticsId) {{
          store.setActiveSessionAnalyticsId({json.dumps(chat_id)});
        }}
      }}
      return {{ ready: true }};
    }})()"""
    await chat.evaluate(open_diag_js, intent=EvaluateIntent.SYNC_PROBE)
    probe = await _wait_ui_state(chat, OPEN_DIAGNOSTICS_JS, timeout_sec=90.0)
    assert probe.get("ready") is True, json.dumps(probe, ensure_ascii=False)


async def _assert_trace_dialog_and_replay(chat: McpChatSession, tool_names: list[str], turn_started: datetime) -> None:
    """The trace view shows the tool-call card; the replay shows the tool chip and is no longer than the turn."""
    trace_probe = await _wait_ui_state(chat, trace_dialog_probe_js(tool_names), timeout_sec=90.0)
    assert trace_probe.get("ready") is True, json.dumps(trace_probe, ensure_ascii=False)
    assert trace_probe.get("toolRows", 0) >= 1, json.dumps(trace_probe, ensure_ascii=False)
    assert trace_probe.get("hasEnterReplay") is True, json.dumps(trace_probe, ensure_ascii=False)

    replay_click = await _wait_ui_state(chat, ENTER_REPLAY_JS, timeout_sec=60.0)
    assert replay_click.get("ready") is True, json.dumps(replay_click, ensure_ascii=False)
    replay_probe = await _wait_ui_state(chat, REPLAY_END_STATE_JS, timeout_sec=60.0)
    assert replay_probe.get("ready") is True, (
        f"replay_click={json.dumps(replay_click, ensure_ascii=False)} replay_probe={json.dumps(replay_probe, ensure_ascii=False)}"
    )
    assert replay_probe.get("toolChips", 0) >= 1, json.dumps(replay_probe, ensure_ascii=False)

    total = replay_probe["totalSeconds"]
    turn_seconds = (datetime.now(UTC) - turn_started).total_seconds()
    assert isinstance(total, int | float) and total <= turn_seconds + _REPLAY_SLACK_SEC, {
        "replay_total_seconds": total,
        "turn_seconds_so_far": round(turn_seconds, 1),
        "replay_text": replay_probe.get("text"),
    }


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.asyncio
@pytest.mark.parametrize("zone", [pytest.param(_EAST, id="east_of_utc"), pytest.param(_WEST, id="west_of_utc")])
async def test_chrome_ui_lineage_trace_replay(
    e2e_resource_ledger: E2EResourceLedger,
    zone: str,
) -> None:
    """Real UI chat turn → lineage trace API → the finished chat opened anew in ``zone`` → trace dialog → replay player."""
    api_url = get_e2e_api_url()
    wait_e2e_provider_ready(api_url=api_url, timeout_sec=120.0)

    client = ChromeMcpClient(request_timeout_sec=120.0)
    await asyncio.to_thread(client.start)
    try:
        page: McpPage | None = None
        try:
            page = await asyncio.to_thread(client.new_page, BASE_URL, timeout_ms=120_000)
        except TimeoutError:
            await asyncio.sleep(2.0)
            page = await asyncio.to_thread(client.new_page, BASE_URL, timeout_ms=120_000)
        assert page is not None, "new_page returned no page"
        chat = McpChatSession(client, page)
        await chat.bootstrap(BASE_URL, timeout_sec=120.0)
        turn_started = datetime.now(UTC)
        chat_id, api_url, lineage = await _run_session(chat, e2e_resource_ledger)
        assert lineage["lineaged"], f"no lineaged tool calls: {lineage}"
        assert_export_times_and_turns(api_url, chat_id, not_before=turn_started)
        moments = stored_message_moments(api_url, chat_id)
        # T3-T5: a viewer in ``zone`` opens the finished chat, its trace view and its replay.
        with emulated_time_zone(client, page, zone):
            await _reload_chat(chat, chat_id)
            await _assert_labels_show_viewer_clock(chat, moments, zone)
            await _open_diagnostics(chat, chat_id)
            await _assert_trace_dialog_and_replay(chat, lineage["tool_names"], turn_started)
    finally:
        await asyncio.to_thread(client.close)


async def _wait_ui_state(
    chat: McpChatSession,
    expression: str,
    *,
    timeout_sec: float,
) -> dict[str, object]:
    deadline = time.monotonic() + timeout_sec
    last: dict[str, object] = {}
    while time.monotonic() < deadline:
        heartbeat_once()
        try:
            result = await chat.evaluate(
                expression,
                intent=EvaluateIntent.BRIDGE_POLL,
            )
        except (RuntimeError, TimeoutError):
            await asyncio.sleep(1.5)
            continue
        if isinstance(result, dict) and result.get("ready") is True:
            return result
        last = result if isinstance(result, dict) else {"raw": str(result)[:200]}
        await asyncio.sleep(1.0)
    raise AssertionError(f"UI state not ready within {timeout_sec}s: {json.dumps(last, ensure_ascii=False)}")
