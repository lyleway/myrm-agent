"""Chrome LIVE E2E: a fast-search turn that spends its tool-call budget shows the refused call as a spent budget.

A real fast-search turn in the WebUI asks for more searches than the mode's tool-call budget allows, so the call over the
budget is refused by LangChain's tool-call cap. Nothing is mocked: the real model, the real search service and the real
stream. The run spends about one search per budget slot, so it needs a working search key.

Contract asserted on the real UI and on the persisted history:
* the refused call's step is drawn in the warning tone, named "Call Limit Reached" (not as a failure of a tool) and carries
  no fault-side label such as "Tool-side issue";
* the persisted step keeps the ``tool_call_limit`` category and names no fault side;
* the run's stop reason still reports the ``max_tool_calls`` limit as the pipeline's, exactly as before.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from http.client import HTTPResponse
from pathlib import Path
from typing import cast

import pytest

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.mcp_ui import McpChatSession  # noqa: E402
from cdp_chat.support import (  # noqa: E402
    fetch_chat_messages,
    fetch_config_value,
    get_e2e_api_url,
    put_config_value,
    wait_e2e_provider_ready,
)
from e2e_core.wave_ledger import maybe_register_e2e_chat  # noqa: E402

from tests.support.chrome_mcp_e2e import (  # noqa: E402
    get_e2e_ui_url,
    guarded_urlopen,
    open_mcp_page_async,
    prepare_e2e_ui_session,
    warm_ui_route,
)
from tests.support.e2e_provider_seed import seed_live_e2e_providers  # noqa: E402
from tests.support.e2e_runtime_guard import E2EResourceLedger, heartbeat_once  # noqa: E402
from tests.support.fast_search_turn import run_fast_search_turn  # noqa: E402
from tests.support.test_secrets import resolve_test_env  # noqa: E402

_TURN_WAIT_SEC = 420.0
_UI_WAIT_SEC = 60.0
_PERSIST_WAIT_SEC = 30.0

# Twice the fast mode's budget of eight calls, one topic per call, so a model that follows the request reaches the cap.
_PROMPT = (
    "请依次对下面 12 个主题各调用一次 web_search 工具，每次只搜一个主题，不要合并，也不要跳过：Python 3.14、Rust 1.90、"
    "Go 1.25、Node.js 24、TypeScript 5.9、Java 25、Kotlin 2.2、Swift 6.2、PHP 8.5、Ruby 3.4、Zig 0.15、Deno 2.5。"
    "搜完后用一句话说明每个主题的最新版本。"
)

# The text the refused call is named with, in both locales of the UI, and the fault-side labels it must not carry.
_LIMIT_LABELS = ("Call Limit Reached", "已达调用上限")
_FAULT_SIDE_LABELS = ("Tool-side issue", "工具侧问题")

_PREP_FAST_SEARCH_JS = """(async () => {
  const bridge = window.__MYRM_E2E_CHAT__;
  if (!bridge) return { ready: false, err: 'no-bridge' };
  await bridge.ensureProviders?.();
  bridge.setWorkflowMode?.(false);
  bridge.setActionMode?.('fast');
  await bridge.ensureChatSession?.({ preserveActionMode: true });
  bridge.setSseCaptureMessageId?.(null);
  delete window.__MYRM_E2E_BLOCK_SEARCH_SYNC__;
  if (typeof bridge.pinLiteModelForE2e === 'function') {
    await bridge.pinLiteModelForE2e({ preserveActionMode: true });
  } else if (typeof bridge.pinBasicModelForE2e === 'function') {
    await bridge.pinBasicModelForE2e({ preserveActionMode: true });
  }
  bridge.setActionMode?.('fast');
  if (typeof bridge.syncSearchServicesFromE2eApi === 'function') {
    await bridge.syncSearchServicesFromE2eApi();
  }
  const debug = bridge.debugProviderState?.() ?? null;
  const search = bridge.debugSearchState?.() ?? null;
  const sendReady = bridge.isSendReady?.() === true;
  const hasInput = !!document.querySelector('[data-chat-input]');
  const mode = bridge.getActionMode?.() ?? null;
  return {
    ready: hasInput && sendReady && !!debug?.selection && mode === 'fast'
      && Number(search?.enabledCount ?? 0) > 0,
    sendReady,
    hasInput,
    actionMode: mode,
    searchEnabled: Number(search?.enabledCount ?? 0),
    selection: debug?.selection ?? null,
  };
})()"""

# Opens the step panel of the chat (it holds one assistant message) and reports every badge named like the refused
# call, with its classes, and whether the panel shows any fault-side label.
_STEP_PANEL_JS = """((limitLabels, faultLabels) => {
  const toggle = document.querySelector('[data-testid="progress-steps-toggle"]');
  const panel = document.querySelector('[data-testid="progress-steps-panel"]');
  if (!toggle || !panel) return { mounted: false };
  if (toggle.getAttribute('data-expanded') !== 'true') toggle.click();
  const text = panel.textContent || '';
  const badges = Array.from(panel.querySelectorAll('*'))
    .filter((el) => el.children.length === 0 && limitLabels.includes((el.textContent || '').trim()))
    .map((el) => ({ text: (el.textContent || '').trim(), cls: String(el.className) }));
  return {
    mounted: true,
    expanded: toggle.getAttribute('data-expanded') === 'true',
    badges,
    faultLabelsShown: faultLabels.filter((label) => text.includes(label)),
  };
})"""


def _ensure_search_services(api_url: str) -> None:
    """Configure the search service the turn searches with, exactly as the settings page persists it."""
    current = fetch_config_value("searchServices", api_url=api_url)
    configs = current.get("searchServiceConfigs")
    if isinstance(configs, list) and configs:
        return
    api_key = resolve_test_env("TAVILY_API_KEY") or resolve_test_env("SEARCH_API_KEY")
    if not api_key:
        pytest.fail("The turn runs real searches: set TAVILY_API_KEY or SEARCH_API_KEY, or configure a search service")
    item: dict[str, object] = {
        "id": f"e2e-search-{uuid.uuid4().hex[:8]}",
        "name": "E2E Search",
        "enabled": True,
        "priority": 1,
        "search_service": resolve_test_env("SEARCH_SERVICE", "tavily") or "tavily",
        "api_key": api_key,
        "createdAt": int(time.time() * 1000),
    }
    put_config_value("searchServices", {"searchServiceConfigs": [item]}, api_url=api_url)


def _delete_chat(api_url: str, chat_id: str) -> None:
    request = urllib.request.Request(f"{api_url}/api/v1/chats/{chat_id}", method="DELETE")
    try:
        with cast(HTTPResponse, guarded_urlopen(request, timeout_sec=30.0)):
            pass
    except urllib.error.HTTPError:
        pass


def _stored_assistant(api_url: str, chat_id: str) -> tuple[list[dict[str, object]], dict[str, object]]:
    """The progress steps and the metadata of the chat's assistant message as the backend persisted them."""
    for message in fetch_chat_messages(chat_id, api_url=api_url):
        if message.get("role") != "assistant":
            continue
        meta = message.get("metadata")
        metadata = meta if isinstance(meta, dict) else {}
        raw = message.get("progressSteps") or metadata.get("progressSteps")
        steps = [step for step in raw if isinstance(step, dict)] if isinstance(raw, list) else []
        return steps, metadata
    return [], {}


async def _wait_stored_refusal(api_url: str, chat_id: str) -> tuple[list[dict[str, object]], dict[str, object]]:
    """Poll the persisted message until a step carries the limit category; the row may land a moment after the turn."""
    deadline = asyncio.get_running_loop().time() + _PERSIST_WAIT_SEC
    while True:
        steps, metadata = _stored_assistant(api_url, chat_id)
        if any(step.get("error_category") == "tool_call_limit" for step in steps) or asyncio.get_running_loop().time() > deadline:
            return steps, metadata
        heartbeat_once()
        await asyncio.sleep(1.0)


async def _wait_refusal_badge(chat: McpChatSession) -> dict[str, object]:
    """Open the step panel and poll until the refused call's badge is drawn."""
    deadline = asyncio.get_running_loop().time() + _UI_WAIT_SEC
    last: dict[str, object] = {}
    while asyncio.get_running_loop().time() < deadline:
        heartbeat_once()
        script = f"({_STEP_PANEL_JS})({json.dumps(list(_LIMIT_LABELS))}, {json.dumps(list(_FAULT_SIDE_LABELS))})"
        raw = await chat.evaluate(script, await_promise=False)
        last = raw if isinstance(raw, dict) else {"raw": raw}
        if last.get("badges"):
            return last
        await asyncio.sleep(2.0)
    return last


def _outline(steps: list[dict[str, object]]) -> str:
    """One line per step, so a turn that never reached the cap reads as a model that stopped early."""
    return "; ".join(
        f"{step.get('tool_name')}:{step.get('status')}:{step.get('error_category')}:{step.get('fault_side')}" for step in steps
    )


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.asyncio
async def test_the_call_over_the_tool_call_budget_is_shown_as_a_spent_budget_chrome_e2e(
    e2e_resource_ledger: E2EResourceLedger,
) -> None:
    """Lane-C: fast search over its budget -> refused step -> warning tone, no fault side, limit still reported."""
    api_base = get_e2e_api_url()
    prepare_e2e_ui_session(api_base)
    seed_live_e2e_providers(api_base)
    _ensure_search_services(api_base)
    if not wait_e2e_provider_ready(timeout_sec=90.0):
        pytest.fail("Provider readiness gate failed - run ./myrm-dev ready --chrome")

    ui_base = get_e2e_ui_url().rstrip("/")
    warm_ui_route("/", timeout_sec=90.0)
    session = await open_mcp_page_async(ui_base, timeout_ms=120_000, request_timeout_sec=180.0)
    chat_id = ""
    try:
        active_api_base = get_e2e_api_url()
        seed_live_e2e_providers(active_api_base)
        _ensure_search_services(active_api_base)
        chat = McpChatSession(session.client, session.page)
        await chat.bootstrap(ui_base, navigate=False, timeout_sec=180.0)
        prep = await chat.evaluate(_PREP_FAST_SEARCH_JS, await_promise=True)
        assert isinstance(prep, dict) and prep.get("ready") is True, prep
        await chat.click_new_chat()
        prep = await chat.evaluate(_PREP_FAST_SEARCH_JS, await_promise=True)
        assert isinstance(prep, dict) and prep.get("ready") is True, prep
        heartbeat_once()

        turn = await run_fast_search_turn(chat, _PROMPT, turn=1, timeout_sec=_TURN_WAIT_SEC)
        chat_id = str(turn.get("chatId") or "")
        assert chat_id, turn
        maybe_register_e2e_chat(chat_id)

        steps, metadata = await _wait_stored_refusal(active_api_base, chat_id)
        print(f"E2E_LIMIT_STORED_STEPS: {_outline(steps)}", flush=True)
        refused = [step for step in steps if step.get("error_category") == "tool_call_limit"]
        assert refused, f"no step was refused by the tool-call cap (the model stopped before the budget?): {_outline(steps)}"
        assert all(step.get("fault_side") in (None, "unknown") for step in refused), refused

        stop_reason = metadata.get("stopReason")
        detail = stop_reason.get("detail") if isinstance(stop_reason, dict) else None
        assert isinstance(stop_reason, dict) and stop_reason.get("code") == "engine_limit_reached", stop_reason
        assert isinstance(detail, dict) and detail.get("limit_type") == "max_tool_calls", stop_reason
        assert detail.get("fault_side") == "harness_pipeline", stop_reason

        panel = await _wait_refusal_badge(chat)
        print(f"E2E_LIMIT_STEP_PANEL: {json.dumps(panel, ensure_ascii=False)}", flush=True)
        badges = panel.get("badges")
        assert isinstance(badges, list) and badges, panel
        for badge in badges:
            assert "text-amber-600" in badge["cls"], badge
            assert "bg-destructive" not in badge["cls"], badge
        assert panel.get("faultLabelsShown") == [], panel
    finally:
        if chat_id:
            _delete_chat(get_e2e_api_url(), chat_id)
        await session.aclose()
