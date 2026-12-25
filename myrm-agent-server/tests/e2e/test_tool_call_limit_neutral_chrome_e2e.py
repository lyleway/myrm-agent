"""Chrome LIVE E2E: an agent turn that spends its tool-call cap shows the refused call as a spent budget.

The cap is the one a user's agent carries (``engine_params.max_tool_calls``): the agent turn asks for more searches than
the cap allows, so the call over the cap is refused by LangChain's tool-call cap. The real model and the real stream run
the turn; the search service is a loopback provider that answers every query, so the cap is spent by the model's calls and
neither a provider's quota nor its outage decides whether the turn reaches it.

Contract asserted on the real UI and on the persisted history:
* the refused call's step is drawn in the warning tone, named "Call Limit Reached" (not as a failure of a tool) and carries
  no fault-side label such as "Tool-side issue";
* the persisted step keeps the ``tool_call_limit`` category and names no fault side;
* the run's stop reason reports the ``max_tool_calls`` limit as the pipeline's.
"""

from __future__ import annotations

import json
import sys
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.support import (  # noqa: E402
    fetch_chat_messages,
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
from tests.support.chrome_skill_hooks_composer import agent_bound, drive_chat_turn  # noqa: E402
from tests.support.chrome_skill_hooks_live_e2e import SkillChat  # noqa: E402
from tests.support.e2e_provider_seed import seed_live_e2e_providers  # noqa: E402
from tests.support.e2e_runtime_guard import E2EResourceLedger, heartbeat_once  # noqa: E402
from tests.support.search_provider_standins import ServingSearchProvider, pin_search_through  # noqa: E402

_TURN_WAIT_SEC = 420.0
_UI_WAIT_SEC = 60.0
_TOOL_CALL_CAP = 3

# Far more topics than the agent's cap, one topic per call, so a model that follows the request reaches the cap.
_PROMPT = (
    "请依次对下面 12 个主题各调用一次 web_search 工具，每次只搜一个主题，不要合并，也不要跳过：Python 3.14、Rust 1.90、"
    "Go 1.25、Node.js 24、TypeScript 5.9、Java 25、Kotlin 2.2、Swift 6.2、PHP 8.5、Ruby 3.4、Zig 0.15、Deno 2.5。"
    "搜完后用一句话说明每个主题的最新版本。"
)

# The text the refused call is named with, in both locales of the UI, and the fault-side labels it must not carry.
_LIMIT_LABELS = ("Call Limit Reached", "已达调用上限")
_FAULT_SIDE_LABELS = ("Tool-side issue", "工具侧问题")

# Points the page's search services at the backend's pinned provider, ready once the page has one enabled.
_SYNC_SEARCH_SERVICES_JS = """(async () => {
  const bridge = window.__MYRM_E2E_CHAT__;
  if (!bridge) return { ready: false, err: 'no-bridge' };
  if (typeof bridge.syncSearchServicesFromE2eApi === 'function') {
    await bridge.syncSearchServicesFromE2eApi();
  }
  const enabled = Number(bridge.debugSearchState?.()?.enabledCount ?? 0);
  return { ready: enabled > 0, searchEnabled: enabled };
})()"""

# Opens the step panel of the chat (it holds one assistant message) and reports every badge named like the refused
# call, with its classes, and whether the panel shows any fault-side label; ready once a badge is drawn.
_STEP_PANEL_JS = """((limitLabels, faultLabels) => {
  const toggle = document.querySelector('[data-testid="progress-steps-toggle"]');
  const panel = document.querySelector('[data-testid="progress-steps-panel"]');
  if (!toggle || !panel) return { ready: false, mounted: false };
  if (toggle.getAttribute('data-expanded') !== 'true') toggle.click();
  const text = panel.textContent || '';
  const badges = Array.from(panel.querySelectorAll('*'))
    .filter((el) => el.children.length === 0 && limitLabels.includes((el.textContent || '').trim()))
    .map((el) => ({ text: (el.textContent || '').trim(), cls: String(el.className) }));
  return {
    ready: badges.length > 0,
    mounted: true,
    expanded: toggle.getAttribute('data-expanded') === 'true',
    badges,
    faultLabelsShown: faultLabels.filter((label) => text.includes(label)),
  };
})"""


@pytest.fixture
def search_stand_in() -> Iterator[ServingSearchProvider]:
    """The loopback search provider the turn searches through; it answers every query and counts the ones it got."""
    with ServingSearchProvider() as provider:
        yield provider


def _create_capped_agent(api_url: str, suffix: str) -> str:
    """A custom agent whose only built-in tool is web search and whose run may make ``_TOOL_CALL_CAP`` tool calls.

    Parallel tool calls are off, so the model's calls arrive one at a time and the cap is spent call by call.
    """
    created = http_json(
        "POST",
        f"{api_url}/api/v1/user-agents",
        body={
            "name": f"Tool Call Cap E2E {suffix}",
            "description": "Live E2E agent whose run may make only a few tool calls",
            "system_prompt": "You look up software versions. Search the web with one web_search call per topic and answer only from the results.",
            "skill_ids": [],
            "mcp_ids": [],
            "enabled_builtin_tools": ["web_search"],
            "engine_params": {"max_tool_calls": _TOOL_CALL_CAP, "enable_parallel_tool_calls": False},
        },
    )
    assert isinstance(created, dict), created
    data = created.get("data")
    agent_id = data.get("id") if isinstance(data, dict) else created.get("id")
    assert isinstance(agent_id, str) and agent_id, created
    return agent_id


def _create_chat(api_url: str, chat_id: str, agent_id: str) -> None:
    created = http_json(
        "POST",
        f"{api_url}/api/v1/chats/",
        body={
            "chat_id": chat_id,
            "title": "Tool call cap E2E",
            "agent_id": agent_id,
            "action_mode": "agent",
            "messages": [],
        },
    )
    assert isinstance(created, dict) and created.get("success") is True, created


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


def _wait_stored_turn_end(api_url: str, chat_id: str) -> tuple[list[dict[str, object]], dict[str, object]]:
    """Poll the persisted assistant message until it carries the completion status the turn's terminal event writes."""
    deadline = time.monotonic() + _TURN_WAIT_SEC
    while True:
        steps, metadata = _stored_assistant(api_url, chat_id)
        if metadata.get("completionStatus") or time.monotonic() > deadline:
            return steps, metadata
        heartbeat_once()
        time.sleep(2.0)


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
def test_the_call_over_the_tool_call_budget_is_shown_as_a_spent_budget_chrome_e2e(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger, search_stand_in: ServingSearchProvider
) -> None:
    """Lane-C: an agent over its tool-call cap -> refused step -> warning tone, no fault side, limit still reported."""
    api_url = get_e2e_api_url()
    ui_url = get_e2e_ui_url()
    prepare_e2e_ui_session(api_url)
    seed_live_e2e_providers(api_url)
    pin_search_through(api_url, search_stand_in)
    if not wait_e2e_provider_ready(timeout_sec=90.0):
        pytest.fail("Provider readiness gate failed - run ./myrm-dev ready --chrome")

    suffix = uuid.uuid4().hex[:8]
    agent_id = _create_capped_agent(api_url, suffix)
    e2e_resource_ledger.register("agent", agent_id)
    chat_id = f"e2etoolcap{suffix}"
    _create_chat(api_url, chat_id, agent_id)
    e2e_resource_ledger.register("chat", chat_id)
    probe = SkillChat(
        skill_name="", agent_id=agent_id, chat_id=chat_id, out=tmp_path, log_offset=snapshot_backend_log_offset(api_url)
    )
    wait_agent_bound = agent_bound(agent_id)

    def before_send(client: ChromeMcpClient, page: McpPage) -> None:
        wait_agent_bound(client, page)
        # The page's own settings sync may write its copy back, so the pin is repeated right before the send.
        pin_search_through(api_url, search_stand_in)
        synced = wait_for_state(client, page, _SYNC_SEARCH_SERVICES_JS, timeout_sec=_UI_WAIT_SEC)
        assert synced.get("ready") is True, synced

    def judge_refusal(client: ChromeMcpClient, page: McpPage) -> None:
        steps, metadata = _wait_stored_turn_end(api_url, chat_id)
        print(f"E2E_LIMIT_STORED_STEPS: {_outline(steps)}", flush=True)
        print(f"E2E_LIMIT_PROVIDER_REQUESTS: {len(search_stand_in.tokens)}", flush=True)
        assert search_stand_in.tokens, f"no search reached the loopback provider, the turn searched elsewhere: {_outline(steps)}"
        refused = [step for step in steps if step.get("error_category") == "tool_call_limit"]
        assert refused, f"no step was refused by the tool-call cap (the model stopped before the cap?): {_outline(steps)}"
        assert all(step.get("fault_side") in (None, "unknown") for step in refused), refused

        stop_reason = metadata.get("stopReason")
        detail = stop_reason.get("detail") if isinstance(stop_reason, dict) else None
        assert isinstance(stop_reason, dict) and stop_reason.get("code") == "engine_limit_reached", stop_reason
        assert isinstance(detail, dict) and detail.get("limit_type") == "max_tool_calls", stop_reason
        assert detail.get("fault_side") == "harness_pipeline", stop_reason

        panel = wait_for_state(
            client,
            page,
            f"({_STEP_PANEL_JS})({json.dumps(list(_LIMIT_LABELS))}, {json.dumps(list(_FAULT_SIDE_LABELS))})",
            timeout_sec=_UI_WAIT_SEC,
        )
        print(f"E2E_LIMIT_STEP_PANEL: {json.dumps(panel, ensure_ascii=False)}", flush=True)
        badges = panel.get("badges")
        assert isinstance(badges, list) and badges, panel
        for badge in badges:
            assert "text-amber-600" in badge["cls"], badge
            assert "bg-destructive" not in badge["cls"], badge
        assert panel.get("faultLabelsShown") == [], panel

    drive_chat_turn(ui_url, probe, _PROMPT, invoke_skill=False, before_send=before_send, while_open=judge_refusal)
