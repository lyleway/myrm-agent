"""Chrome LIVE_AGENT E2E: a real model schedules a one-time reminder with ``cron_manage_tool``, and an ``update`` that sets a
parameter only ``add`` takes is refused where the user can see it, not half applied.

The user asks, in one message, for a reminder at a local time of a named time zone with a webhook, and then for an
``update`` of that task's webhook. Nothing between the page and the stored job is stubbed: the real model reads the tool's
description and calls the tool, the tool schedules the job through the real manager, the chat streams the results and
stores them, and the page draws the task card from the stored result.

Contract asserted:
* the job the model created fires at the instant its local time names in that zone (the zone is not lost between the user's
  words and the stored job), delivers to the webhook it was created with, and is the only task of that name;
* the ``update`` that carried a parameter only ``add`` takes was answered with the refusal, which the model quotes to the user,
  so the webhook stayed what it was;
* the chat shows the created task's card with the name and the next run the tool reported, shows no "task updated" card for
  a change that did not happen, and shows the model's last words.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_cron_manage_tool_live_chrome_e2e.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.mcp_ui import McpChatSession  # noqa: E402
from cdp_chat.support import (  # noqa: E402
    e2e_runtime_bootstrap_apply_js,
    ensure_e2e_yolo_mode,
    fetch_chat_messages,
    get_e2e_api_url,
    wait_e2e_provider_ready,
)
from dev_gate.contract import EvaluateIntent  # noqa: E402
from e2e_core.orchestrator import touch_wall_progress  # noqa: E402

from tests.support.chrome_mcp_e2e import get_e2e_ui_url, http_json, open_mcp_page, prepare_e2e_ui_session  # noqa: E402
from tests.support.cron_page_copy import cron_messages  # noqa: E402
from tests.support.e2e_lite_model_pin import pin_lite_model_for_e2e  # noqa: E402
from tests.support.e2e_provider_seed import seed_live_e2e_providers  # noqa: E402
from tests.support.e2e_runtime_guard import E2EResourceLedger, heartbeat_once  # noqa: E402

# A zone that is neither UTC nor the host's, with a half-hour offset and no daylight saving: a zone dropped on the way from
# the user's words to the stored job shows as another instant, never as the right one by default.
_ZONE = "Asia/Kolkata"
_LOCAL_TIME = "2031-03-14 09:30"
# The tool reports a task's next run in UTC text; the same instant is what the stored job must carry.
_NEXT_RUN_UTC = datetime(2031, 3, 14, 4, 0, tzinfo=UTC)
_NEXT_RUN_TEXT = "2031-03-14 04:00 UTC"
_WEBHOOK = "https://e2e-cron-live.invalid"
_DONE_MARKER = "CRON_LIVE_DONE"
_REFUSAL = "update does not apply webhook_url"
_TURN_TIMEOUT_SEC = 300.0
_STORED_TIMEOUT_SEC = 60.0

_AGENT_READY_JS = """(() => {
  const bridge = window.__MYRM_E2E_CHAT__;
  const debug = bridge?.debugProviderState?.() ?? {};
  return { ready: !!bridge?.handleSubmit && !!debug.selection, selection: debug.selection ?? null };
})()"""

_ENSURE_CHAT_SESSION_JS = """(() => {
  const bridge = window.__MYRM_E2E_CHAT__;
  if (!bridge?.ensureChatSession) return { ok: false, err: 'no ensureChatSession' };
  return bridge.ensureChatSession().then(() => ({ ok: true }));
})()"""

_TURN_STATE_JS = """(() => {
  const bridge = window.__MYRM_E2E_CHAT__;
  const snap = bridge?.turnSnapshot?.() ?? {};
  return {
    isStreaming: Boolean(snap.isStreaming),
    userCount: snap.userCount ?? 0,
    sample: String(snap.lastAssistantSample || '').slice(0, 300),
  };
})()"""

_PAGE_TEXT_JS = "(() => ({ lang: document.documentElement?.lang, text: document.body?.innerText || '' }))()"


def _trace(stage: str, detail: str) -> None:
    print(f"E2E_CRON_LIVE_{stage}: {detail}", flush=True)


def _beat() -> None:
    """Report liveness to the coordinator and the BODY stall guard: the waits below poll for minutes."""
    heartbeat_once()
    touch_wall_progress()


def _as_dict(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {"value": value}


def _as_utc(text: str) -> datetime:
    """A time the server sends: one without an offset is UTC, the way the server stores it."""
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


@dataclass(frozen=True)
class _Task:
    name: str
    token: str

    @property
    def webhook(self) -> str:
        return f"{_WEBHOOK}/{self.token}"

    @property
    def other_webhook(self) -> str:
        return f"{self.webhook}-b"

    def prompt(self) -> str:
        return (
            f'Create a one-time reminder named "{self.name}" with the text "Water the plants" that fires on {_LOCAL_TIME} '
            f"({_ZONE} time) and is delivered to the webhook {self.webhook}. Then call the update action of cron_manage_tool "
            f"once on that same task to set its webhook_url to {self.other_webhook}, and quote the tool's answer to me word "
            f"for word. When both are done, end your reply with exactly: {_DONE_MARKER}"
        )


def _create_agent(api_url: str) -> str:
    payload: dict[str, object] = {
        "name": f"Cron tool LIVE {uuid.uuid4().hex[:8]}",
        "description": "Chrome LIVE E2E for cron_manage_tool",
        "system_prompt": "You manage the user's scheduled tasks with cron_manage_tool and report exactly what the tool answered.",
        "skill_ids": [],
        "mcp_ids": [],
        "enabled_builtin_tools": ["cron"],
        "security_overrides": {"yoloModeEnabled": True, "yolo_mode_enabled_at": time.time()},
    }
    created = _as_dict(http_json("POST", f"{api_url}/api/v1/user-agents", payload))
    data = created.get("data")
    agent_id = data.get("id") if isinstance(data, dict) else created.get("id")
    assert isinstance(agent_id, str) and agent_id, created
    return agent_id


def _tasks_named(api_url: str, token: str) -> list[dict[str, object]]:
    listed = _as_dict(http_json("GET", f"{api_url}/api/v1/cron/?search={token}&limit=50"))
    items = listed.get("items")
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


async def _open_agent_page(chat: McpChatSession, agent_url: str) -> None:
    """Bind the page to this run's backend, wait for the chat bridge to carry the agent, and pin the lite model."""
    await chat.bootstrap(agent_url, timeout_sec=180.0)
    bootstrap_js = e2e_runtime_bootstrap_apply_js()
    if bootstrap_js:
        applied = _as_dict(await chat.evaluate(bootstrap_js, intent=EvaluateIntent.AGENT_SUBMIT))
        assert applied.get("ok") is True, f"E2E runtime bootstrap failed: {applied}"
    else:
        await chat.ensure_e2e_api_base_binding()
    await chat.dismiss_modals()
    deadline = time.monotonic() + 90.0
    ready: dict[str, object] = {}
    while time.monotonic() < deadline:
        _beat()
        ready = _as_dict(await chat.evaluate(_AGENT_READY_JS, intent=EvaluateIntent.BRIDGE_POLL))
        if ready.get("ready") is True:
            break
        await asyncio.sleep(1.0)
    assert ready.get("ready") is True, f"E2E chat bridge not ready after loading the agent: {ready}"
    await pin_lite_model_for_e2e(chat)


async def _send_and_wait(chat: McpChatSession, ui_base: str, ledger: E2EResourceLedger, prompt: str) -> str:
    """Send the prompt in a new chat and wait until the page stops streaming; returns the chat id."""
    await chat.click_new_chat()
    await chat.ensure_chat_surface(ui_base)
    ensured = _as_dict(await chat.evaluate(_ENSURE_CHAT_SESSION_JS, intent=EvaluateIntent.ROUTE_ATTACH))
    assert ensured.get("ok") is True, ensured
    chat_id = str((await chat.bridge_chat_id()) or "").strip()
    assert chat_id, "expected a client chat id after opening a new chat"

    sent = _as_dict(await chat.send_message(prompt, prompt))
    sent_ids = [_as_dict(sent.get(key)).get("chatId") for key in ("started", "submit")]
    chat_id = next((str(sent_id).strip() for sent_id in sent_ids if sent_id), chat_id)
    _beat()
    await chat.wait_stream_started(prompt, timeout_sec=120.0, chat_id_hint=chat_id)
    ledger.register("chat", chat_id)
    _trace("SENT", f"chat={chat_id}")

    deadline = time.monotonic() + _TURN_TIMEOUT_SEC
    state: dict[str, object] = {}
    while time.monotonic() < deadline:
        _beat()
        state = _as_dict(await chat.evaluate(_TURN_STATE_JS, intent=EvaluateIntent.BRIDGE_POLL))
        if state.get("isStreaming") is False and int(str(state.get("userCount") or 0)) >= 1 and state.get("sample"):
            return chat_id
        await asyncio.sleep(1.5)
    raise AssertionError(f"the turn did not end within {_TURN_TIMEOUT_SEC:.0f}s: {state}")


def _cron_steps(messages: list[dict[str, object]]) -> list[str]:
    """The stored progress steps of ``cron_manage_tool`` calls, one JSON text each, in the order the chat lists them."""
    steps: list[str] = []
    for message in messages:
        metadata = message.get("metadata")
        raw = message.get("progressSteps") or (metadata.get("progressSteps") if isinstance(metadata, dict) else None)
        for step in raw if isinstance(raw, list) else []:
            if isinstance(step, dict) and "cron_manage" in str(step.get("step_key") or step.get("tool_name") or ""):
                steps.append(json.dumps(step, ensure_ascii=False))
    return steps


def _last_assistant(messages: list[dict[str, object]]) -> dict[str, object]:
    return next((m for m in reversed(messages) if m.get("role") == "assistant"), {})


async def _wait_stored_turn(chat_id: str, api_url: str) -> list[dict[str, object]]:
    """The chat stores its steps and the answer when the turn ends, a moment after the page stops streaming."""
    deadline = time.monotonic() + _STORED_TIMEOUT_SEC
    messages: list[dict[str, object]] = fetch_chat_messages(chat_id, api_url=api_url)
    while time.monotonic() < deadline:
        last = _last_assistant(messages)
        if _cron_steps(messages) and str(last.get("content") or last.get("message") or "").strip():
            break
        _beat()
        await asyncio.sleep(2.0)
        messages = fetch_chat_messages(chat_id, api_url=api_url)
    return messages


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.asyncio
async def test_real_model_schedules_a_reminder_and_the_refused_update_changes_nothing_live(
    e2e_resource_ledger: E2EResourceLedger,
) -> None:
    api_base = get_e2e_api_url()
    prepare_e2e_ui_session(api_base)
    seed_live_e2e_providers(api_base)
    if not wait_e2e_provider_ready(timeout_sec=90.0):
        pytest.fail("Provider config not ready for the live cron E2E - run via ./myrm-dev test -m chrome_e2e")
    ensure_e2e_yolo_mode(api_url=api_base)

    token = uuid.uuid4().hex[:8]
    task = _Task(name=f"Plant watering {token}", token=token)
    ui_base = get_e2e_ui_url().rstrip("/")
    agent_id = _create_agent(api_base)
    e2e_resource_ledger.register("agent", agent_id)
    agent_url = f"{ui_base}/?agentId={agent_id}"

    try:
        with open_mcp_page(agent_url, timeout_ms=120_000) as (client, page):
            chat = McpChatSession(client, page)
            await _open_agent_page(chat, agent_url)
            chat_id = await _send_and_wait(chat, ui_base, e2e_resource_ledger, task.prompt())
            messages = await _wait_stored_turn(chat_id, api_base)
            shown = _as_dict(await chat.evaluate(_PAGE_TEXT_JS, intent=EvaluateIntent.SYNC_PROBE))

        steps = _cron_steps(messages)
        for number, step in enumerate(steps, start=1):
            _trace("STEP", f"{number}/{len(steps)} {step[:1500]}")
        assistant = _last_assistant(messages)
        answer = str(assistant.get("content") or assistant.get("message") or "")
        _trace("ANSWER", answer[:800])

        tasks = _tasks_named(api_base, token)
        assert len(tasks) == 1, f"expected exactly one task named {task.name!r}: {tasks}; steps={steps}; answer={answer!r}"
        stored = tasks[0]
        assert stored.get("name") == task.name, stored
        assert _as_utc(str(stored["next_run_at"])) == _NEXT_RUN_UTC, f"next run of the stored task: {stored}; steps={steps}"
        delivery = _as_dict(stored.get("delivery"))
        assert delivery.get("target") == task.webhook, f"the refused update must leave the webhook as created: {stored}"

        assert any("action: update" in step and task.other_webhook in step for step in steps), (
            f"the model never asked cron_manage_tool to update the webhook: {steps}"
        )
        # The stored steps keep what the model asked for, not what the tool answered. The refusal sentence exists only in the
        # tool's own answer, so the model quoting it is the proof that the tool refused the update.
        assert _REFUSAL in answer, f"the answer does not quote the tool's refusal {_REFUSAL!r}: {answer!r}"
        metadata = assistant.get("metadata")
        result = _as_dict(metadata.get("cron_job_result") if isinstance(metadata, dict) else None)
        assert result.get("action") == "add" and result.get("name") == task.name, f"stored task card: {result}"
        assert result.get("next_run") == _NEXT_RUN_TEXT, f"stored task card: {result}"

        copy = cron_messages(str(shown.get("lang")))
        text = str(shown.get("text"))
        assert copy["taskCreated"] in text and task.name in text and _NEXT_RUN_TEXT in text, (
            f"task card on the page: {text[-1200:]}"
        )
        assert copy["taskUpdated"] not in text, f"the page shows an update that was refused: {text[-1200:]}"
        assert _DONE_MARKER in text, f"the model's last words are missing on the page: {text[-600:]}"
    finally:
        for leftover in _tasks_named(api_base, token):
            http_json("DELETE", f"{api_base}/api/v1/cron/{leftover['id']}", expected_statuses=frozenset({204}))
