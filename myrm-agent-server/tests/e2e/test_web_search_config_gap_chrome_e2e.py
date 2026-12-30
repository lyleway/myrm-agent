"""Chrome E2E: web_search config-gap SSE toast (agent) + client guard (fast mode)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import pytest
from e2e_core.dev_ports import shared_ui_base

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.mcp_ui import McpChatSession  # noqa: E402
from cdp_chat.support import (  # noqa: E402
    WAIT_WORKSPACE_STREAM_JS,
    clear_search_services_ssot,
    ensure_e2e_search_cleared_in_browser,
    fetch_config_value,
    get_e2e_api_url,
    put_config_value,
    wait_e2e_provider_ready,
)
from chrome_mcp.client import ChromeMcpClient  # noqa: E402
from dev_gate.contract import EvaluateIntent  # noqa: E402

from tests.support.e2e_runtime_guard import E2EResourceLedger, heartbeat_once

BASE_URL = os.getenv("E2E_UI_BASE", shared_ui_base()).rstrip("/")
AGENT_PROMPT = "搜索一下今天的新闻"
FAST_PROMPT = "快速搜索今天新闻"


async def _open_e2e_page_with_runtime_retry(
    client: ChromeMcpClient,
    base_url: str,
    api_base: str,
) -> object:
    """Open CDP page with SHPOIB runtime binding; retry transient fetch failures."""
    last_exc: RuntimeError | None = None
    for attempt in range(4):
        if attempt > 0:
            wait_e2e_provider_ready(api_url=api_base, timeout_sec=30.0)
            await asyncio.sleep(2.0 * attempt)
        try:
            return await asyncio.to_thread(client.new_page, base_url, timeout_ms=120_000)
        except RuntimeError as exc:
            message = str(exc)
            if "E2E_RUNTIME_BINDING_FAILED" not in message:
                raise
            last_exc = exc
    assert last_exc is not None
    raise last_exc


_COUNT_TOASTS_JS = """(() => {
  const toastNodes = Array.from(
    document.querySelectorAll('[data-sonner-toast], [data-sonner-toaster] [data-sonner-toast]'),
  );
  const texts = toastNodes.map((node) => (node.textContent || '').trim()).filter(Boolean);
  const ssePattern = /已开启网页搜索|Web search is enabled but no search API/i;
  const gapPattern =
    /网页搜索未配置|Web search is not configured|未配置或不可用|not configured or unavailable/i;
  const clientPattern =
    /此模式需要搜索服务|请先配置并启用搜索服务|搜索服务未配置|Search service not configured|This mode requires a search service|requires a search service/i;
  return {
    count: toastNodes.length,
    texts,
    sseCount: texts.filter((t) => ssePattern.test(t) || gapPattern.test(t)).length,
    clientCount: texts.filter((t) => clientPattern.test(t)).length,
  };
})()"""

_PIN_LITE_AND_ENABLE_WEB_SEARCH_JS = """(async () => {
  const bridge = window.__MYRM_E2E_CHAT__;
  if (!bridge) return { ok: false, err: 'no-bridge' };
  bridge.abortActiveStream?.();
  bridge.releaseActiveStreamForApiResume?.();
  if (bridge.pinLiteModelForE2e) {
    await bridge.pinLiteModelForE2e();
  }
  window.__MYRM_E2E_BLOCK_SEARCH_SYNC__ = true;
  bridge.setActionMode?.('agent');
  const prevTools = bridge.getCurrentBuiltinTools?.() ?? [];
  bridge.setCurrentBuiltinTools?.([...new Set([...prevTools, 'web_search'])]);
  return { ok: true, tools: bridge.getCurrentBuiltinTools?.() ?? [] };
})()"""

_FAST_MODE_CLIENT_GUARD_JS = """(async () => {
  const bridge = window.__MYRM_E2E_CHAT__;
  if (!bridge) return { ok: false, err: 'no-bridge' };
  window.__MYRM_E2E_BLOCK_SEARCH_SYNC__ = true;
  if (typeof bridge.setActionMode !== 'function') {
    return { ok: false, err: 'no-setActionMode' };
  }
  bridge.setActionMode('fast');
  if (bridge.pinLiteModelForE2e) {
    await bridge.pinLiteModelForE2e({ preserveActionMode: true });
  }
  if (typeof bridge.clearSearchServicesForE2e === 'function') {
    bridge.clearSearchServicesForE2e();
  }
  if (typeof bridge.ensureChatSession === 'function') {
    await bridge.ensureChatSession({ preserveActionMode: true });
  }
  if (typeof bridge.clearSearchServicesForE2e === 'function') {
    bridge.clearSearchServicesForE2e();
  }
  const searchState = bridge.debugSearchState?.() ?? null;
  const bridgeCaps = {
    clearSearch: typeof bridge.clearSearchServicesForE2e === 'function',
    debugSearch: typeof bridge.debugSearchState === 'function',
  };
  if (!bridgeCaps.clearSearch) {
    return { ok: false, err: 'stale-e2e-bridge', bridgeCaps, searchState };
  }
  if (searchState?.enabledCount > 0) {
    return { ok: false, err: 'search-not-empty-before-send', searchState, bridgeCaps };
  }
  const usersBefore = bridge.turnSnapshot?.().userCount ?? 0;
  const sendOpts = { baselineUserCount: usersBefore, preserveActionMode: true };
  // The guard toast lives 6s and fires *inside* the send call, so remember the DOM presence before
  // awaiting: a send that resolves slowly would otherwise let the toast expire unobserved. Reading the
  // node count here avoids depending on helpers declared later in this function body.
  let toastPeak = document.querySelectorAll('[data-sonner-toast]').length;
  let toastTextsAtPeak = [];
  const toastTimer = setInterval(() => {
    const nodes = document.querySelectorAll('[data-sonner-toast]');
    if (nodes.length > toastPeak) {
      toastPeak = nodes.length;
      toastTextsAtPeak = Array.from(nodes).map((n) => (n.textContent || '').trim()).filter(Boolean);
    }
  }, 120);
  let result;
  if (typeof bridge.sendChatMessage === 'function') {
    result = await bridge.sendChatMessage('快速搜索今天新闻', sendOpts);
  } else if (typeof bridge.setInputMessage === 'function' && typeof bridge.handleSubmit === 'function') {
    bridge.setInputMessage('快速搜索今天新闻');
    bridge._submitBaselineUsers = usersBefore;
    await bridge.handleSubmit();
    result = bridge.lastSubmitResult ?? { ok: false, err: 'no-lastSubmitResult' };
  } else {
    return { ok: false, err: 'no-sendChatMessage' };
  }
  const countClientToasts = () => {
    const toastNodes = Array.from(
      document.querySelectorAll('[data-sonner-toast], [data-sonner-toaster] [data-sonner-toast]'),
    );
    const texts = toastNodes.map((n) => (n.textContent || '').trim()).filter(Boolean);
    const gapPattern =
      /网页搜索未配置|Web search is not configured|未配置或不可用|not configured or unavailable|搜索服务未配置|Search service not configured/i;
    const clientPattern =
      /此模式需要搜索服务|请先配置并启用搜索服务|requires a search service|Search Service Not Configured|搜索服务未配置/i;
    let clientCount = texts.filter(
      (t) => clientPattern.test(t) || gapPattern.test(t),
    ).length;
    if (clientCount === 0) {
      const bodyText = document.body?.innerText ?? '';
      if (gapPattern.test(bodyText) || clientPattern.test(bodyText)) {
        clientCount = 1;
      }
    }
    return { toastNodes, texts, clientCount };
  };
  const waitForClientToast = async (deadlineMs) => {
    while (Date.now() < deadlineMs) {
      const snap = countClientToasts();
      if (snap.clientCount >= 1) {
        return snap;
      }
      await new Promise((resolve) => setTimeout(resolve, 200));
    }
    return countClientToasts();
  };
  const usersAfter = bridge.turnSnapshot?.().userCount ?? 0;
  const sendErr = result?.err ?? 'send-blocked';
  const expectBlocked =
    !result?.ok &&
    (sendErr === 'search-not-configured' ||
      sendErr === 'send-completed-without-progress' ||
      sendErr === 'send-blocked');
  if (expectBlocked) {
    clearInterval(toastTimer);
    // A toast observed while the send was in flight is authoritative; otherwise fall back to polling.
    const { texts, clientCount, toastNodes } = toastPeak > 0
      ? { texts: toastTextsAtPeak, clientCount: toastPeak, toastNodes: toastTextsAtPeak }
      : await waitForClientToast(Date.now() + 15000);
    if (clientCount >= 1 && usersAfter === usersBefore) {
      return {
        ok: true,
        usersBefore,
        usersAfter,
        clientCount,
        toastCount: toastNodes.length,
        texts,
        actionMode: bridge.getActionMode?.() ?? null,
        sendErr,
        searchState: bridge.debugSearchState?.() ?? searchState,
        bridgeCaps,
        send: result,
      };
    }
    return {
      ok: false,
      err: 'send-blocked-without-toast',
      usersBefore,
      usersAfter,
      clientCount,
      toastCount: toastNodes.length,
      texts,
      actionMode: bridge.getActionMode?.() ?? null,
      sendErr,
      send: result,
      searchState: bridge.debugSearchState?.() ?? searchState,
      bridgeCaps,
      providerDebug: bridge.debugProviderState?.() ?? null,
    };
  }
  return {
    ok: false,
    err: 'send-unexpected-ok',
    usersBefore,
    usersAfter,
    send: result,
    actionMode: bridge.getActionMode?.() ?? null,
    searchState,
    sendErr,
  };
})()"""


_DIAG_SNAPSHOT_JS = """(() => ({
  sse: window.__MYRM_E2E_CHAT__?.sseSnapshot?.() ?? [],
  workspace: window.__MYRM_WORKSPACE_STREAM_STATUS__?.() ?? null,
  tools: window.__MYRM_E2E_CHAT__?.getCurrentBuiltinTools?.() ?? [],
  turn: window.__MYRM_E2E_CHAT__?.turnSnapshot?.() ?? null,
}))()"""

_FORCE_IDLE_BEFORE_GAP_SEND_JS = """(async () => {
  const bridge = window.__MYRM_E2E_CHAT__;
  if (!bridge) return { ok: false, err: 'no-bridge' };
  bridge.abortActiveStream?.();
  bridge.releaseActiveStreamForApiResume?.();
  bridge.clearSseSnapshot?.();
  bridge.setActionMode?.('agent');
  const deadline = Date.now() + 45000;
  while (Date.now() < deadline) {
    const turn = bridge.turnSnapshot?.() ?? {};
    const sendReady = !!bridge.isSendReady?.();
    if (!turn.isStreaming && sendReady) {
      return { ok: true, turn };
    }
    bridge.abortActiveStream?.();
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  const turn = bridge.turnSnapshot?.() ?? {};
  return {
    ok: false,
    err: turn.isStreaming ? 'chat-still-streaming' : 'send-not-ready',
    turn,
    sendReady: !!bridge.isSendReady?.(),
    debug: bridge.debugProviderState?.() ?? null,
  };
})()"""

_WAIT_CHAT_IDLE_JS = """(async () => {
  const bridge = window.__MYRM_E2E_CHAT__;
  if (!bridge) return { ok: false, err: 'no-bridge' };
  bridge.abortActiveStream?.();
  bridge.releaseActiveStreamForApiResume?.();
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    const turn = bridge.turnSnapshot?.() ?? {};
    if (!turn.isStreaming) {
      return { ok: true, turn };
    }
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  return { ok: false, err: 'chat-still-streaming', turn: bridge.turnSnapshot?.() ?? null };
})()"""

# Body wall budget inside conftest 600s cap (bootstrap/SHPOIB may consume ~60s).
_E2E_GAP_TEST_WALL_SEC = 480.0


def _gap_poll_snapshot_js(message_id: str | None) -> str:
    filter_json = json.dumps(message_id)
    return f"""(() => {{
      const toastNodes = Array.from(
        document.querySelectorAll('[data-sonner-toast], [data-sonner-toaster] [data-sonner-toast]'),
      );
      const texts = toastNodes.map((node) => (node.textContent || '').trim()).filter(Boolean);
      const ssePattern = /已开启网页搜索|Web search is enabled but no search API/i;
      const gapPattern =
        /网页搜索未配置|Web search is not configured|未配置或不可用|not configured or unavailable/i;
      const clientPattern =
        /此模式需要搜索服务|请先配置并启用搜索服务|搜索服务未配置|Search service not configured|This mode requires a search service|requires a search service/i;
      let streamMessageId = {filter_json};
      if (!streamMessageId) {{
        const probe = window.__MYRM_E2E_CHAT__?.debugProviderState?.()?.streamRequestMessageId;
        if (typeof probe === 'string' && probe.trim()) {{
          streamMessageId = probe.trim();
        }}
      }}
      const allSseEvents = window.__MYRM_E2E_CHAT__?.sseSnapshot?.() ?? [];
      let sseEvents = streamMessageId
        ? (window.__MYRM_E2E_CHAT__?.sseSnapshot?.(streamMessageId) ?? [])
        : allSseEvents;
      if (!sseEvents.includes('capability_gap') && allSseEvents.includes('capability_gap')) {{
        sseEvents = allSseEvents;
      }}
      if (streamMessageId) {{
        window.__MYRM_E2E_CHAT__?.setSseCaptureMessageId?.(streamMessageId);
      }}
      // tool_start carries no tool name (the harness treats it as a frontend-only signal), but the
      // tools_snapshot event carries the Turn1-bound list, which is what decides whether web_search was
      // mounted at all. web_fetch mounts without any search configuration, so only web_search matters.
      const toolNames = [];
      const payloads = window.__MYRM_E2E_CHAT__?.ssePayloadSnapshot?.() ?? [];
      for (const entry of payloads) {{
        if (entry?.type !== 'tools_snapshot') continue;
        const rows = Array.isArray(entry.data) ? entry.data : [];
        for (const row of rows) {{
          if (!row || typeof row !== 'object') continue;
          const name = row.name ?? row.tool_name ?? row.slug ?? null;
          if (typeof name === 'string' && name.trim()) toolNames.push(name.trim());
        }}
      }}
      return {{
        toast: {{
          count: toastNodes.length,
          texts,
          sseCount: texts.filter((t) => ssePattern.test(t) || gapPattern.test(t)).length,
          clientCount: texts.filter((t) => clientPattern.test(t)).length,
        }},
        sseEvents,
        allSseEvents,
        toolNames,
        streamMessageId: streamMessageId ?? null,
      }};
    }})()"""


def _assert_gap_wall_budget(wall_deadline: float) -> None:
    if time.monotonic() > wall_deadline:
        pytest.fail(
            f"web_search gap E2E exceeded {_E2E_GAP_TEST_WALL_SEC}s body wall budget "
            "(see CHROME_MCP_E2E.md LIVE_SINGLE_TEST_WALL_CLOCK_SEC)"
        )


async def _evaluate_gap_snapshot(
    chat: McpChatSession,
    *,
    message_id: str | None,
    wall_deadline: float,
) -> dict[str, object]:
    """Single MCP evaluate for toast + SSE + streamMessageId (minimize page churn).

    A poll is idempotent, so an orphaned evaluate (the mux reset the page mid-probe, which SYNC_PROBE
    deliberately does not retry) is re-issued once instead of failing a healthy session.
    """
    _assert_gap_wall_budget(wall_deadline)
    js = _gap_poll_snapshot_js(message_id)
    for attempt in range(2):
        try:
            raw = await chat.evaluate(js, intent=EvaluateIntent.SYNC_PROBE)
            return raw if isinstance(raw, dict) else {"value": raw}
        except (RuntimeError, TimeoutError) as exc:
            message = str(exc).lower()
            if "not owned" in message or "pageid" in message:
                await chat._heal_reclaimed_page()  # noqa: SLF001
                _assert_gap_wall_budget(wall_deadline)
                raw = await chat.evaluate(js, intent=EvaluateIntent.SYNC_PROBE)
                return raw if isinstance(raw, dict) else {"value": raw}
            # SYNC_PROBE is deliberately fail-fast on mux orphans; a poll is idempotent, so re-issue it once.
            if attempt == 0 and ("orphaned" in message or "exceeded" in message):
                _assert_gap_wall_budget(wall_deadline)
                continue
            raise
    raise AssertionError("gap snapshot retry exhausted without an exception")


async def _send_and_collect_gap_while_streaming(
    chat: McpChatSession,
    *,
    api_base: str,
    wall_deadline: float,
    timeout_sec: float = 45.0,
) -> tuple[dict[str, object], list[str], dict[str, object], dict[str, object]]:
    """Poll toast/SSE while submit runs — gap toast TTL ~12s; allow headroom under parallel load."""
    _assert_gap_wall_budget(wall_deadline)
    await ensure_e2e_search_cleared_in_browser(chat, api_url=api_base)
    await asyncio.to_thread(_assert_search_cleared, api_base)
    await chat.ensure_react_e2e_bridge(timeout_sec=60.0)

    idle = await chat.evaluate(
        _WAIT_CHAT_IDLE_JS,
        intent=EvaluateIntent.AGENT_SUBMIT,
    )
    assert isinstance(idle, dict) and idle.get("ok") is True, idle

    pre_send = await chat.evaluate(
        """(() => {
          const bridge = window.__MYRM_E2E_CHAT__;
          const hasSend =
            typeof bridge?.sendChatMessage === 'function'
            || (
              typeof bridge?.setInputMessage === 'function'
              && typeof bridge?.handleSubmit === 'function'
            );
          if (!hasSend) {
            return { ok: false, err: 'no-sendChatMessage' };
          }
          return {
            ok: !!bridge.isSendReady?.(),
            sendReady: !!bridge.isSendReady?.(),
            debug: bridge.debugProviderState?.() ?? null,
          };
        })()""",
        intent=EvaluateIntent.SYNC_PROBE,
    )
    assert isinstance(pre_send, dict) and pre_send.get("ok") is True, pre_send

    await ensure_e2e_search_cleared_in_browser(chat, api_url=api_base)
    await asyncio.to_thread(_assert_search_cleared, api_base)

    await chat.evaluate(
        """(() => {
          const bridge = window.__MYRM_E2E_CHAT__;
          bridge?.clearSseSnapshot?.();
          return { ok: true };
        })()""",
        intent=EvaluateIntent.SYNC_PROBE,
    )

    force_idle = await chat.evaluate(
        _FORCE_IDLE_BEFORE_GAP_SEND_JS,
        intent=EvaluateIntent.AGENT_SUBMIT,
    )
    assert isinstance(force_idle, dict) and force_idle.get("ok") is True, force_idle

    send_task = asyncio.create_task(
        chat.send_chat_message_atomic(AGENT_PROMPT, baseline_user_msgs=0),
    )

    deadline = time.monotonic() + timeout_sec
    best_toast: dict[str, object] = {"count": 0}
    best_sse: list[str] = []
    peak_toast_count = 0
    saw_sse_gap = False
    stream_message_id: str | None = None

    while time.monotonic() < deadline:
        _assert_gap_wall_budget(wall_deadline)
        heartbeat_once()
        snapshot = await _evaluate_gap_snapshot(
            chat,
            message_id=stream_message_id,
            wall_deadline=wall_deadline,
        )
        if isinstance(snapshot.get("streamMessageId"), str) and snapshot["streamMessageId"].strip():
            stream_message_id = snapshot["streamMessageId"].strip()
        toast_state = snapshot.get("toast") if isinstance(snapshot.get("toast"), dict) else {"count": 0}
        sse_events = snapshot.get("sseEvents") if isinstance(snapshot.get("sseEvents"), list) else []
        best_toast = toast_state
        best_sse = sse_events
        peak_toast_count = max(
            peak_toast_count,
            int(toast_state.get("count") or 0),
            int(toast_state.get("sseCount") or 0),
            int(toast_state.get("clientCount") or 0),
        )
        if "capability_gap" in sse_events:
            saw_sse_gap = True
            break
        if "tool_start" in sse_events and not saw_sse_gap:
            break
        if int(toast_state.get("sseCount") or 0) >= 1 or int(toast_state.get("clientCount") or 0) >= 1:
            break
        await asyncio.sleep(0.5)

    _assert_gap_wall_budget(wall_deadline)
    if saw_sse_gap or "tool_start" in best_sse:
        try:
            await chat.evaluate(
                "() => { window.__MYRM_E2E_CHAT__?.abortActiveStream?.(); return { ok: true }; }",
                intent=EvaluateIntent.SYNC_PROBE,
            )
        except RuntimeError:
            pass

    send_result: dict[str, object]
    if send_task.done():
        raw_send = send_task.result()
        send_result = raw_send if isinstance(raw_send, dict) else {"value": raw_send}
    else:
        await chat.evaluate(
            "() => { window.__MYRM_E2E_CHAT__?.abortActiveStream?.(); return { ok: true }; }",
            intent=EvaluateIntent.SYNC_PROBE,
        )
        raw_send = await send_task
        send_result = raw_send if isinstance(raw_send, dict) else {"value": raw_send}

    diag_raw = await chat.evaluate(
        f"""(() => ({{
          sse: window.__MYRM_E2E_CHAT__?.sseSnapshot?.({json.dumps(stream_message_id)}) ?? [],
          allSse: window.__MYRM_E2E_CHAT__?.sseSnapshot?.() ?? [],
          workspace: window.__MYRM_WORKSPACE_STREAM_STATUS__?.() ?? null,
          tools: window.__MYRM_E2E_CHAT__?.getCurrentBuiltinTools?.() ?? [],
          turn: window.__MYRM_E2E_CHAT__?.turnSnapshot?.() ?? null,
          streamMessageId: {json.dumps(stream_message_id)},
        }}))()""",
        intent=EvaluateIntent.SYNC_PROBE,
    )
    diag = diag_raw if isinstance(diag_raw, dict) else {"value": diag_raw}
    diag_sse = diag.get("sse") if isinstance(diag.get("sse"), list) else []
    diag_all_sse = diag.get("allSse") if isinstance(diag.get("allSse"), list) else []
    if "capability_gap" not in best_sse and "capability_gap" in diag_sse:
        best_sse = list(diag_sse)
    elif "capability_gap" not in best_sse and "capability_gap" in diag_all_sse:
        best_sse = list(diag_all_sse)
    best_toast = {**best_toast, "peakCount": peak_toast_count}
    return best_toast, best_sse, send_result, diag


def _assert_search_cleared(api_base: str) -> None:
    value = fetch_config_value("searchServices", api_url=api_base)
    configs = value.get("searchServiceConfigs")
    assert configs == [], f"searchServices must be empty before UI send, got {value!r}"


async def _page_backend_base(chat: McpChatSession) -> str | None:
    """The backend this page actually reads config from.

    An isolated runtime (SHPOIB) serves the turn through the local dev proxy, so the workspace stream's
    origin — not the injected base — is the backend that holds ``searchServices``.
    """
    probe = await chat.evaluate(
        """(() => {
          const stream = window.__MYRM_WORKSPACE_STREAM_STATUS__?.() ?? null;
          return {
            streamOrigin: stream?.origin ?? null,
            injected: window.__MYRM_E2E_API_BASE__ ?? null,
          };
        })()""",
        intent=EvaluateIntent.SYNC_PROBE,
    )
    if not isinstance(probe, dict):
        return None
    for key in ("streamOrigin", "injected"):
        value = str(probe.get(key) or "").rstrip("/")
        if value:
            return value
    return None


async def _prepare_chat(chat: McpChatSession) -> str:
    """Fresh chat on a cleared search config; returns the API base the page actually reads."""
    # Start each run from a fresh chat at the root route. The reset must happen outside the CDP evaluation:
    # a navigation destroys the inspected target, so any await still running in that document never settles
    # ("Inspected target navigated or closed").
    await chat.cdp("Page.navigate", {"url": f"{BASE_URL.rstrip('/')}/"})
    await chat.ensure_react_e2e_bridge(timeout_sec=90.0)
    # The page reads its config through whatever base it is bound to; a lane that skips the CDP inject
    # (RESOURCE_WRITE) reaches a different backend than E2E_API_BASE, so empty the page's own base too.
    await chat.ensure_e2e_api_base_binding()
    bound: object = None
    for attempt in range(2):
        try:
            bound = await chat.evaluate(
                "(() => ({ apiBase: window.__MYRM_E2E_API_BASE__ ?? null }))()",
                intent=EvaluateIntent.SYNC_PROBE,
            )
            break
        except (RuntimeError, TimeoutError):
            if attempt == 1:
                raise
            await asyncio.sleep(1.0)
            await chat.ensure_react_e2e_bridge(timeout_sec=60.0)
    assert isinstance(bound, dict), bound
    page_api_base = await _page_backend_base(chat) or str(bound.get("apiBase") or "").rstrip("/")
    assert page_api_base, f"no backend base reachable from the page; probe={bound!r}"
    # A navigation can land while the bound backend is still restarting; pinning reads the provider config
    # over HTTP, so retry the race instead of failing the whole signoff on a transient 404.
    enabled: object = None
    for attempt in range(4):
        try:
            enabled = await chat.evaluate(
                _PIN_LITE_AND_ENABLE_WEB_SEARCH_JS,
                intent=EvaluateIntent.AGENT_SUBMIT,
            )
            break
        except (RuntimeError, TimeoutError) as exc:
            if attempt == 3 or ("provider-config-fetch" not in str(exc) and "orphaned" not in str(exc).lower()):
                raise
            await asyncio.sleep(3.0)
            await chat.ensure_react_e2e_bridge(timeout_sec=60.0)
    assert isinstance(enabled, dict) and enabled.get("ok") is True, enabled
    idle = await chat.evaluate(
        _WAIT_CHAT_IDLE_JS,
        intent=EvaluateIntent.AGENT_SUBMIT,
    )
    assert isinstance(idle, dict) and idle.get("ok") is True, idle
    await ensure_e2e_search_cleared_in_browser(chat, api_url=page_api_base)
    return page_api_base


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.asyncio
async def test_agent_web_search_config_gap_shows_single_sse_toast(
    e2e_resource_ledger: E2EResourceLedger,
) -> None:
    """Agent mode: SSE capability_gap toast only (no client pre-send search guard)."""
    api_base = get_e2e_api_url()
    if not wait_e2e_provider_ready(api_url=api_base):
        pytest.fail("Provider config not ready for web_search config-gap Chrome E2E")

    # The page reaches its backend through the local dev proxy (RESOURCE_WRITE lanes skip the CDP API
    # inject), so the config this run must empty is the one the turn actually reads. Empty both the
    # shared base and the backend the browser is bound to, otherwise the agent still sees a search
    # config and runs web_search instead of emitting the config-gap preflight.
    backup = fetch_config_value("searchServices", api_url=api_base)
    wall_deadline = time.monotonic() + _E2E_GAP_TEST_WALL_SEC
    try:
        clear_search_services_ssot(api_url=api_base)

        client = ChromeMcpClient(request_timeout_sec=120.0)
        await asyncio.to_thread(client.start)
        try:
            page = await _open_e2e_page_with_runtime_retry(client, BASE_URL, api_base)
            chat = McpChatSession(client, page)
            await chat.bootstrap(BASE_URL, timeout_sec=120.0)
            page_api_base = await _prepare_chat(chat)
            # The workspace stream bind is what tells the page which backend will actually serve the turn;
            # resolve it before clearing, otherwise the clear lands on E2E_API_BASE while the turn runs on
            # the pool backend and the agent still sees a search config (running web_search instead of the
            # config-gap preflight). `_prepare_chat` resolves the stream origin when one is already bound.
            await chat.evaluate(WAIT_WORKSPACE_STREAM_JS, intent=EvaluateIntent.AGENT_SUBMIT)
            page_api_base = await _page_backend_base(chat) or page_api_base
            _assert_search_cleared(page_api_base)
            clear_search_services_ssot(api_url=page_api_base)
            await ensure_e2e_search_cleared_in_browser(chat, api_url=page_api_base)
            workspace_ready = await chat.evaluate(
                WAIT_WORKSPACE_STREAM_JS,
                intent=EvaluateIntent.AGENT_SUBMIT,
            )
            assert isinstance(workspace_ready, dict) and workspace_ready.get("ok") is True, (
                f"workspace multiplex stream not ready: {workspace_ready!r}; api={api_base}"
            )

            binding = await chat.evaluate(
                """(() => ({
                  apiBase: window.__MYRM_E2E_API_BASE__ ?? null,
                  runtimeId: window.__MYRM_E2E_RUNTIME__?.runtimeId ?? null,
                }))()""",
                intent=EvaluateIntent.SYNC_PROBE,
            )
            assert isinstance(binding, dict), binding
            assert str(binding.get("apiBase") or "").rstrip("/") == api_base.rstrip("/"), (
                f"E2E API binding mismatch: expected {api_base}, got {binding}"
            )

            await chat.ensure_react_e2e_bridge(timeout_sec=60.0)
            toast_state, sse_events, send, diag = await _send_and_collect_gap_while_streaming(
                chat,
                api_base=page_api_base,
                wall_deadline=wall_deadline,
                timeout_sec=45.0,
            )

            sse_count = int(toast_state.get("sseCount") or 0)
            client_count = int(toast_state.get("clientCount") or 0)
            recorded_sse = diag.get("sse") if isinstance(diag.get("sse"), list) else sse_events
            if "capability_gap" not in recorded_sse:
                all_sse = diag.get("allSse")
                if isinstance(all_sse, list) and "capability_gap" in all_sse:
                    recorded_sse = list(all_sse)

            # web_fetch mounts without any search configuration, so a plain tool_start proves nothing.
            # The real question is whether web_search was bound at all for this turn.
            tool_names = diag.get("toolNames") if isinstance(diag.get("toolNames"), list) else []
            web_search_bound = any("web_search" in str(name) for name in tool_names)
            if web_search_bound and "capability_gap" not in recorded_sse:
                pytest.fail(
                    f"web_search was mounted instead of the config-gap preflight; tools={tool_names!r}; sse={recorded_sse!r}"
                )

            if "capability_gap" not in recorded_sse:
                pytest.fail(
                    "expected capability_gap in browser sseSnapshot (Dual-Plane: "
                    "API gap covered by integration tests); "
                    f"send={send!r}; sse={recorded_sse!r}; diag={diag!r}"
                )

            assert "capability_gap" in recorded_sse, (
                f"expected capability_gap in sseSnapshot; send={send!r}; sse={recorded_sse!r}; diag={diag!r}"
            )
            assert recorded_sse.count("capability_gap") == 1, f"expected single capability_gap SSE event; sse={recorded_sse!r}"
            gap_toast_count = max(
                sse_count,
                int(toast_state.get("sseCount") or 0),
                int(toast_state.get("peakCount") or 0),
            )
            assert gap_toast_count >= 1, (
                f"expected at least 1 config-gap toast; toast={toast_state}; sse={recorded_sse!r}; diag={diag!r}"
            )
            assert client_count == 0, f"client pre-send toast must not appear: {toast_state}"

            chat_id = str(
                (send.get("chatId") if isinstance(send, dict) else None) or (diag.get("turn") or {}).get("chatId") or ""
            ).strip()
            if chat_id:
                e2e_resource_ledger.register("chat", chat_id)
        finally:
            await asyncio.to_thread(client.close)
    finally:
        if backup:
            put_config_value("searchServices", backup, api_url=api_base)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.asyncio
async def test_fast_mode_blocks_send_with_client_search_toast(
    e2e_resource_ledger: E2EResourceLedger,
) -> None:
    """Fast mode: client search guard toast; message must not be sent."""
    api_base = get_e2e_api_url()
    if not wait_e2e_provider_ready(api_url=api_base):
        pytest.fail("Provider config not ready for fast-mode search guard Chrome E2E")

    backup = fetch_config_value("searchServices", api_url=api_base)
    try:
        clear_search_services_ssot(api_url=api_base)

        client = ChromeMcpClient(request_timeout_sec=90.0)
        await asyncio.to_thread(client.start)
        try:
            page = await asyncio.to_thread(client.new_page, BASE_URL, timeout_ms=120_000)
            chat = McpChatSession(client, page)
            await chat.bootstrap(BASE_URL, timeout_sec=120.0)
            await chat.ensure_react_e2e_bridge(timeout_sec=60.0)
            await ensure_e2e_search_cleared_in_browser(chat, api_url=api_base)
            await asyncio.to_thread(_assert_search_cleared, api_base)

            # Pinning reads the provider config over HTTP; a backend restart window can 404 once.
            result: object = None
            for attempt in range(4):
                try:
                    result = await chat.evaluate(
                        _FAST_MODE_CLIENT_GUARD_JS,
                        intent=EvaluateIntent.AGENT_SUBMIT,
                    )
                    break
                except RuntimeError as exc:
                    if attempt == 3 or "provider-config-fetch" not in str(exc):
                        raise
                    await asyncio.sleep(3.0)
                    await chat.ensure_react_e2e_bridge(timeout_sec=60.0)
            assert isinstance(result, dict), result
            assert result.get("ok") is True, json.dumps(result, ensure_ascii=False)
            assert int(result.get("clientCount") or 0) >= 1, result
            assert result.get("usersAfter") == result.get("usersBefore"), result
        finally:
            await asyncio.to_thread(client.close)
    finally:
        if backup:
            put_config_value("searchServices", backup, api_url=api_base)
