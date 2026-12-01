"""One real-model chat turn on the isolated runtime, for the Chrome LIVE E2Es of ``cron_manage_tool``.

[INPUT]
- scripts/dev/lib::cdp_chat, dev_gate, e2e_core (POS: the chat bridge of the real page, the evaluate intents and the BODY
  liveness guard of the Chrome E2E coordinator)
- tests.support.chrome_mcp_e2e (POS: the real Chrome session, the loopback API helpers and the UI session preparation)
- tests.support.context_compaction_e2e (POS: the language cookie that shows the page in Chinese or English)
- tests.support.e2e_provider_seed / e2e_lite_model_pin / e2e_runtime_guard (POS: the providers seeded from the test secrets,
  the pinned lite model and the resource ledger that removes what a run created)

[OUTPUT]
- run_live_cron_turn: seed the providers, create an agent that holds ``cron_manage_tool``, send one prompt through the real
  chat page (in the page language the scenario names) and return what the user would see together with what the chat stored
- LiveTurn: the cron tool calls the model made, its last words, the task card the chat stored and the page's text
- tasks_named / delete_tasks_named: the stored tasks whose name carries a run's token, and their removal
- as_utc / as_dict / trace: shared helpers of the scenarios
- ZONE / DONE_MARKER: the time zone every scenario states its local times in, and the words each prompt asks the model to end
  its reply with, which the page must show once the turn is over

[POS]
Everything the LIVE scenarios share besides their prompt and assertions. Nothing between the page and the stored job is
stubbed: the real model reads the tool's description and calls the tool, the tool schedules through the real manager, the
chat streams and stores the results, and the page draws the task card from the stored result.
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
from tests.support.context_compaction_e2e import ensure_locale, set_locale_cookie  # noqa: E402
from tests.support.e2e_lite_model_pin import pin_lite_model_for_e2e  # noqa: E402
from tests.support.e2e_provider_seed import seed_live_e2e_providers  # noqa: E402
from tests.support.e2e_runtime_guard import E2EResourceLedger, heartbeat_once  # noqa: E402

__all__ = [
    "DONE_MARKER",
    "ZONE",
    "LiveTurn",
    "as_dict",
    "as_utc",
    "delete_tasks_named",
    "run_live_cron_turn",
    "tasks_named",
    "trace",
]

# The zone every scenario states its local times in. It is neither UTC nor the host's, has a half-hour offset and no daylight
# saving: a zone dropped on the way from the user's words to the stored job shows as another instant, never as the right one
# by default.
ZONE = "Asia/Kolkata"
# What each prompt asks the model to end its reply with, which the page must show once the turn is over.
DONE_MARKER = "CRON_LIVE_DONE"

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


@dataclass(frozen=True)
class LiveTurn:
    """What one turn left behind. ``steps`` are the model's calls: a stored step keeps the first three parameters of what the
    model asked for and never what the tool answered. ``result`` is the task card the chat stored with the last answer, empty
    when no call succeeded."""

    chat_id: str
    steps: list[str]
    answer: str
    result: dict[str, object]
    lang: str
    page_text: str


def trace(stage: str, detail: str) -> None:
    print(f"E2E_CRON_LIVE_{stage}: {detail}", flush=True)


def as_dict(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {"value": value}


def as_utc(text: str) -> datetime:
    """A time the server sends: one without an offset is UTC, the way the server stores it."""
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _beat() -> None:
    """Report liveness to the coordinator and the BODY stall guard: the waits below poll for minutes."""
    heartbeat_once()
    touch_wall_progress()


def tasks_named(api_url: str, token: str) -> list[dict[str, object]]:
    listed = as_dict(http_json("GET", f"{api_url}/api/v1/cron/?search={token}&limit=50"))
    items = listed.get("items")
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def delete_tasks_named(api_url: str, token: str) -> None:
    for leftover in tasks_named(api_url, token):
        http_json("DELETE", f"{api_url}/api/v1/cron/{leftover['id']}", expected_statuses=frozenset({204}))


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
    created = as_dict(http_json("POST", f"{api_url}/api/v1/user-agents", payload))
    data = created.get("data")
    agent_id = data.get("id") if isinstance(data, dict) else created.get("id")
    assert isinstance(agent_id, str) and agent_id, created
    return agent_id


async def _open_agent_page(chat: McpChatSession, agent_url: str) -> None:
    """Bind the page to this run's backend, wait for the chat bridge to carry the agent, and pin the lite model."""
    await chat.bootstrap(agent_url, timeout_sec=180.0)
    bootstrap_js = e2e_runtime_bootstrap_apply_js()
    if bootstrap_js:
        applied = as_dict(await chat.evaluate(bootstrap_js, intent=EvaluateIntent.AGENT_SUBMIT))
        assert applied.get("ok") is True, f"E2E runtime bootstrap failed: {applied}"
    else:
        await chat.ensure_e2e_api_base_binding()
    await chat.dismiss_modals()
    deadline = time.monotonic() + 90.0
    ready: dict[str, object] = {}
    while time.monotonic() < deadline:
        _beat()
        ready = as_dict(await chat.evaluate(_AGENT_READY_JS, intent=EvaluateIntent.BRIDGE_POLL))
        if ready.get("ready") is True:
            break
        await asyncio.sleep(1.0)
    assert ready.get("ready") is True, f"E2E chat bridge not ready after loading the agent: {ready}"
    await pin_lite_model_for_e2e(chat)


async def _send_and_wait(chat: McpChatSession, ui_base: str, ledger: E2EResourceLedger, prompt: str) -> str:
    """Send the prompt in a new chat and wait until the page stops streaming; returns the chat id."""
    await chat.click_new_chat()
    await chat.ensure_chat_surface(ui_base)
    ensured = as_dict(await chat.evaluate(_ENSURE_CHAT_SESSION_JS, intent=EvaluateIntent.ROUTE_ATTACH))
    assert ensured.get("ok") is True, ensured
    chat_id = str((await chat.bridge_chat_id()) or "").strip()
    assert chat_id, "expected a client chat id after opening a new chat"

    sent = as_dict(await chat.send_message(prompt, prompt))
    sent_ids = [as_dict(sent.get(key)).get("chatId") for key in ("started", "submit")]
    chat_id = next((str(sent_id).strip() for sent_id in sent_ids if sent_id), chat_id)
    _beat()
    await chat.wait_stream_started(prompt, timeout_sec=120.0, chat_id_hint=chat_id)
    ledger.register("chat", chat_id)
    trace("SENT", f"chat={chat_id}")

    deadline = time.monotonic() + _TURN_TIMEOUT_SEC
    state: dict[str, object] = {}
    while time.monotonic() < deadline:
        _beat()
        state = as_dict(await chat.evaluate(_TURN_STATE_JS, intent=EvaluateIntent.BRIDGE_POLL))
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


async def run_live_cron_turn(ledger: E2EResourceLedger, prompt: str, *, locale: str | None = None) -> LiveTurn:
    """Send ``prompt`` to a fresh agent that holds ``cron_manage_tool`` and return the finished, stored turn.

    ``locale`` shows the page in that language for the turn: the chat request carries the page's language, and the agent
    writes its tool descriptions in it. The language cookie is removed afterwards so it does not outlive the run.
    """
    api_base = get_e2e_api_url()
    prepare_e2e_ui_session(api_base)
    seed_live_e2e_providers(api_base)
    if not wait_e2e_provider_ready(timeout_sec=90.0):
        pytest.fail("Provider config not ready for the live cron E2E - run via ./myrm-dev test -m chrome_e2e")
    ensure_e2e_yolo_mode(api_url=api_base)

    ui_base = get_e2e_ui_url().rstrip("/")
    agent_id = _create_agent(api_base)
    ledger.register("agent", agent_id)
    agent_url = f"{ui_base}/?agentId={agent_id}"
    with open_mcp_page(agent_url, timeout_ms=120_000) as (client, page):
        chat = McpChatSession(client, page)
        if locale:
            ensure_locale(client, page, locale, page_url=agent_url)
        try:
            await _open_agent_page(chat, agent_url)
            chat_id = await _send_and_wait(chat, ui_base, ledger, prompt)
            messages = await _wait_stored_turn(chat_id, api_base)
            shown = as_dict(await chat.evaluate(_PAGE_TEXT_JS, intent=EvaluateIntent.SYNC_PROBE))
        finally:
            if locale:
                set_locale_cookie(client, page, None)

    steps = _cron_steps(messages)
    for number, step in enumerate(steps, start=1):
        trace("STEP", f"{number}/{len(steps)} {step[:1500]}")
    assistant = _last_assistant(messages)
    answer = str(assistant.get("content") or assistant.get("message") or "")
    trace("ANSWER", answer[:800])
    metadata = assistant.get("metadata")
    card = metadata.get("cron_job_result") if isinstance(metadata, dict) else None
    return LiveTurn(
        chat_id, steps, answer, card if isinstance(card, dict) else {}, str(shown.get("lang")), str(shown.get("text"))
    )
