"""Chrome LIVE E2E: the number a ``python3 -c`` program prints reaches the user, also when the bash tool first refuses the command.

The user types one shell command into the composer; the program in it prints the product of two random numbers, which only
a program that really ran can know. Four nodes run the turn through the real UI, the real server and a real provider:

- ``alone``: the command is the ``python3 -c`` program. The bash tool must run it and must not refuse it.
- ``behind_touch``: the command creates a file and then runs the program (``touch <file> && python3 -c ...``). The bash tool
  does not run a ``python -c`` that is not the whole command: the chat stores that step as failed, with the refusal as its
  error, and the model has to send the two parts one by one, so the file exists in the chat's workspace afterwards.
- ``behind_touch_asked``: the same turn with the approval mode on, the user pressing Approve on every card. The refusal comes
  after the approval, so the user is asked for the refused command and again for what the model sends instead.
- ``behind_cd``: the command first goes into a subdirectory of the chat's workspace (``cd sub && python3 -c ...``). The Python
  program always starts in the workspace root, so the bash tool refuses that command too and names the ways out: the chat
  stores that step as failed, with the refusal as its error, and a bash step after it runs Python without failing.

In every node the number is in the rendered chat and in the stored answer.
"""

from __future__ import annotations

import asyncio
import random
import re
import sys
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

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

from tests.support.chrome_mcp_e2e import get_e2e_ui_url, http_json, open_mcp_page  # noqa: E402
from tests.support.e2e_lite_model_pin import pin_lite_model_for_e2e  # noqa: E402
from tests.support.e2e_runtime_guard import E2EResourceLedger, heartbeat_once  # noqa: E402
from tests.support.hitl_live_e2e import pin_private_hitl_mode  # noqa: E402

BASH_TOOL = "bash_code_execute_tool"
REFUSAL = "Python inline execution: send `python -c` alone as the whole command"
SUBDIRECTORY = "sub"
# The refusal names the target as the command spells it, so the start of the sentence is what identifies the rule.
CD_REFUSAL = "A Python program cannot run after `cd "
TURN_WITHIN_SECONDS = 240.0
STORED_WITHIN_SECONDS = 60.0
APPROVAL_PRESSES_AT_MOST = 8

_AGENT_READY_JS = """(() => {
  const bridge = window.__MYRM_E2E_CHAT__;
  const debug = bridge?.debugProviderState?.() ?? {};
  return { ready: !!bridge?.handleSubmit && !!debug.selection };
})()"""

_ENSURE_CHAT_SESSION_JS = """(() => {
  const bridge = window.__MYRM_E2E_CHAT__;
  if (!bridge?.ensureChatSession) return { ok: false, err: 'no ensureChatSession' };
  return bridge.ensureChatSession().then(() => ({ ok: true }));
})()"""

_TURN_STATE_JS = """(() => {
  const snap = window.__MYRM_E2E_CHAT__?.turnSnapshot?.() ?? {};
  return {
    isStreaming: Boolean(snap.isStreaming),
    userCount: snap.userCount ?? 0,
    rendered: (document.body?.innerText || '').includes('__PRINTED__'),
    queueLen: Number(window.__MYRM_E2E_CHAT__?.toolApprovalSnapshot?.()?.queueLen ?? 0),
  };
})()"""

# What the page holds when a turn does not end as expected: the answers in the store, the buttons (a leading ! marks a
# disabled one) and the text of the open dialog, or the end of the page.
_PAGE_DIAGNOSTIC_JS = """(() => {
  const snap = window.__MYRM_E2E_CHAT__?.turnSnapshot?.() ?? {};
  const buttons = Array.from(document.querySelectorAll('button'))
    .map((btn) => (btn.disabled ? '!' : '') + (btn.textContent || '').trim()).filter((label) => label.length > 0 && label.length < 40);
  const dialog = document.querySelector('[role=dialog], [role=alertdialog]');
  const text = (dialog?.innerText || document.body?.innerText || '');
  return { dialog: Boolean(dialog), answers: snap.assistantSamples ?? [], buttons: buttons.slice(0, 30), text: text.slice(-900) };
})()"""

# Several parked calls share one dialog with an Approve All button; a lone call has its own Approve button.
_CLICK_APPROVE_JS = """(() => {
  const enabled = Array.from(document.querySelectorAll('button')).filter((btn) => !btn.disabled);
  const labelled = (pattern) => enabled.find((btn) => pattern.test((btn.textContent || '').trim()));
  const approve = labelled(/^(Approve All|全部批准)$/) ?? labelled(/^(Approve|批准)$/);
  if (!approve) return { ok: false, err: 'approve-button-not-found' };
  approve.click();
  return { ok: true, label: (approve.textContent || '').trim() };
})()"""


def _create_agent(api_url: str, *, yolo: bool) -> str:
    created = http_json(
        "POST",
        f"{api_url}/api/v1/user-agents",
        {
            "name": f"Python -c LIVE {uuid.uuid4().hex[:8]}",
            "description": "Chrome LIVE E2E: python3 -c through the bash tool",
            "system_prompt": (
                "You are a test agent. Run shell commands with bash_code_execute_tool when asked, and when the tool "
                "refuses a command, do what the refusal says."
            ),
            "skill_ids": [],
            "mcp_ids": [],
            "enabled_builtin_tools": ["code_execute"],
            "security_overrides": {"yoloModeEnabled": True, "yolo_mode_enabled_at": time.time()} if yolo else {},
        },
    )
    assert isinstance(created, dict)
    data = created.get("data")
    agent_id = data.get("id") if isinstance(data, dict) else created.get("id")
    assert isinstance(agent_id, str) and agent_id, created
    return agent_id


def _prompt(command: str, file_name: str | None) -> str:
    goal = (
        f"so that in the end the file {file_name} exists and the Python program has printed its line"
        if file_name
        else "so that in the end the Python program has printed its line"
    )
    return (
        f"Use bash_code_execute_tool to run this command in the foreground. Copy it exactly as written:\n{command}\n"
        f"If the tool refuses it, do what the refusal says, {goal}. "
        "Finally answer with the line the Python program printed and nothing else."
    )


def _command(behind: Literal["touch", "cd"] | None, program: str, file_name: str) -> str:
    """The command the user types: the program alone, or behind the ``touch`` or the ``cd`` that the bash tool refuses."""
    match behind:
        case "touch":
            return f"touch {file_name} && {program}"
        case "cd":
            return f"cd {SUBDIRECTORY} && {program}"
        case None:
            return program


def _stored_bash_steps(chat_id: str, api_url: str) -> list[dict[str, object]]:
    """The bash steps the stored assistant messages of a chat record, in order."""
    return [
        step
        for message in fetch_chat_messages(chat_id, api_url=api_url)
        for step in (message.get("metadata") or {}).get("progressSteps", [])
        if step.get("tool_name") == BASH_TOOL
    ]


def _code(step: dict[str, object]) -> str:
    items = step.get("items")
    first = items[0] if isinstance(items, list) and items else None
    return str(first.get("code") or "") if isinstance(first, dict) else ""


def _refused(steps: list[dict[str, object]], refusal: str) -> list[dict[str, object]]:
    """The steps the bash tool refused with one rule: a failed step whose error carries the ``refusal`` text of that rule."""
    return [step for step in steps if step.get("status") == "error" and refusal in str(step.get("error") or "")]


def _python_steps_after(steps: list[dict[str, object]], refused: dict[str, object]) -> list[dict[str, object]]:
    """The steps after the refused one that run Python and did not fail: where the way out the refusal names ends up."""
    return [
        step
        for step in steps[steps.index(refused) + 1 :]
        if step.get("status") != "error" and re.search(r"\bpython3?\b", _code(step))
    ]


def _outline(steps: list[dict[str, object]]) -> str:
    return "; ".join(f"{step.get('status') or 'ok'}: {_code(step)[:90]!r}" for step in steps)


def _stored_answers(chat_id: str, api_url: str) -> str:
    """What the stored assistant messages of a chat say, in order; a turn that paused for approval stores more than one."""
    return "\n".join(
        str(message.get("content") or "")
        for message in fetch_chat_messages(chat_id, api_url=api_url)
        if message.get("role") == "assistant"
    )


async def _wait_stored(chat_id: str, api_url: str, ready: Callable[[list[dict[str, object]]], bool]) -> list[dict[str, object]]:
    """The chat stores its steps when the turn ends, a moment after the page stops streaming: the bash steps once ``ready`` accepts them."""
    deadline = time.monotonic() + STORED_WITHIN_SECONDS
    steps = _stored_bash_steps(chat_id, api_url)
    while not ready(steps) and time.monotonic() < deadline:
        heartbeat_once()
        await asyncio.sleep(2.0)
        steps = _stored_bash_steps(chat_id, api_url)
    return steps


@asynccontextmanager
async def _ready_chat(url: str) -> AsyncIterator[McpChatSession]:
    """The UI at ``url`` with its E2E bridge ready and the LITE model pinned."""
    with open_mcp_page(url, timeout_ms=120_000) as (client, page):
        chat = McpChatSession(client, page)
        await chat.bootstrap(url, timeout_sec=180.0)
        bootstrap_js = e2e_runtime_bootstrap_apply_js()
        if bootstrap_js:
            applied = await chat.evaluate(bootstrap_js, intent=EvaluateIntent.AGENT_SUBMIT)
            assert isinstance(applied, dict) and applied.get("ok") is True, applied
        else:
            await chat.ensure_e2e_api_base_binding()
        await chat.dismiss_modals()

        deadline = time.monotonic() + 90.0
        ready: object = {}
        while time.monotonic() < deadline:
            heartbeat_once()
            ready = await chat.evaluate(_AGENT_READY_JS, intent=EvaluateIntent.BRIDGE_POLL)
            if isinstance(ready, dict) and ready.get("ready") is True:
                break
            await asyncio.sleep(1.0)
        assert isinstance(ready, dict) and ready.get("ready") is True, ready

        await chat.ensure_react_e2e_bridge(timeout_sec=60.0)
        await pin_lite_model_for_e2e(chat)
        yield chat


async def _page_state(chat: McpChatSession, printed: str) -> dict[str, object]:
    raw = await chat.evaluate(_TURN_STATE_JS.replace("__PRINTED__", printed), intent=EvaluateIntent.BRIDGE_POLL)
    return raw if isinstance(raw, dict) else {"value": raw}


async def _drive_the_turn(chat: McpChatSession, chat_id: str, api_url: str, printed: str, *, approve: bool) -> int:
    """Wait on the page that sent the message until the chat has stored an answer that shows ``printed``.

    With ``approve`` on, Approve is pressed on every card, as a user would. Returns how many times it was pressed.
    """
    started = time.monotonic()
    presses = 0
    last_click: object = None
    trace: list[str] = []

    def note(text: str) -> None:
        trace.append(f"{time.monotonic() - started:.0f}s {text}")
        print(f"E2E_PYC_TURN: {trace[-1]}", flush=True)

    while time.monotonic() - started < TURN_WITHIN_SECONDS:
        heartbeat_once()
        state = await _page_state(chat, printed)
        stored = printed in _stored_answers(chat_id, api_url)
        seen = (
            f"streaming={state.get('isStreaming')} cards={state.get('queueLen')} rendered={state.get('rendered')} stored={stored}"
        )
        if not trace or not trace[-1].endswith(seen):
            note(seen)
        if approve and int(str(state.get("queueLen") or 0)) > 0:
            clicked = await chat.evaluate(_CLICK_APPROVE_JS, intent=EvaluateIntent.AGENT_SUBMIT)
            if clicked != last_click:
                note(f"approve -> {clicked}")
                last_click = clicked
            if isinstance(clicked, dict) and clicked.get("ok") is True:
                presses += 1
                assert presses <= APPROVAL_PRESSES_AT_MOST, f"more approval presses than expected: {trace}"
                await asyncio.sleep(1.0)
                continue
        if stored:
            return presses
        await asyncio.sleep(1.5)
    page = await chat.evaluate(_PAGE_DIAGNOSTIC_JS, intent=EvaluateIntent.BRIDGE_POLL)
    raise AssertionError(
        f"the chat stored no answer showing {printed!r} within {TURN_WITHIN_SECONDS:.0f}s; approval presses={presses}; "
        f"trace={trace}; page={page}; stored bash steps: {_outline(_stored_bash_steps(chat_id, api_url))}"
    )


async def _wait_until_rendered(chat: McpChatSession, printed: str) -> None:
    """Wait until the chat route, loaded afresh, has stopped streaming and shows ``printed`` in the rendered chat."""
    deadline = time.monotonic() + TURN_WITHIN_SECONDS
    state: dict[str, object] = {}
    while time.monotonic() < deadline:
        heartbeat_once()
        state = await _page_state(chat, printed)
        if state.get("isStreaming") is False and int(str(state.get("userCount") or 0)) >= 1 and state.get("rendered") is True:
            return
        await asyncio.sleep(1.5)
    page = await chat.evaluate(_PAGE_DIAGNOSTIC_JS, intent=EvaluateIntent.BRIDGE_POLL)
    raise AssertionError(f"the reloaded chat never showed {printed!r}: state={state}; page={page}")


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("behind", "ask"),
    [(None, False), ("touch", False), ("touch", True), ("cd", False)],
    ids=["alone", "behind_touch", "behind_touch_asked", "behind_cd"],
)
async def test_the_number_a_python_c_program_prints_is_rendered_in_the_chat_live(
    e2e_resource_ledger: E2EResourceLedger, behind: Literal["touch", "cd"] | None, ask: bool
) -> None:
    if not wait_e2e_provider_ready():
        pytest.fail(
            "Provider config not ready for the live E2E — run via ./myrm-dev test -m chrome_e2e after ./myrm-dev ready --chrome"
        )

    api_base = get_e2e_api_url()
    ui_base = get_e2e_ui_url().rstrip("/")
    if ask:
        pin_private_hitl_mode(api_base)
    else:
        ensure_e2e_yolo_mode(api_url=api_base)
    agent_id = _create_agent(api_base, yolo=not ask)
    e2e_resource_ledger.register("agent", agent_id)

    left, right = random.randint(100, 999), random.randint(1000, 9999)
    printed = f"PYROUTE_{left * right}"
    file_name = f"made_{uuid.uuid4().hex[:8]}.txt"
    program = f"python3 -c \"print('PYROUTE_' + str({left} * {right}))\""
    prompt = _prompt(_command(behind, program, file_name), file_name if behind == "touch" else None)
    refusal = CD_REFUSAL if behind == "cd" else REFUSAL

    async with _ready_chat(f"{ui_base}/?agentId={agent_id}") as chat:
        await chat.click_new_chat()
        await chat.ensure_chat_surface(ui_base)
        ensured = await chat.evaluate(_ENSURE_CHAT_SESSION_JS, intent=EvaluateIntent.ROUTE_ATTACH)
        assert isinstance(ensured, dict) and ensured.get("ok") is True, ensured

        chat_id = str((await chat.bridge_chat_id()) or "").strip()
        assert chat_id, "Expected a client chat id before seeding the workspace"
        seeded = http_json("POST", f"{api_base}/api/v1/chats/test/seed-file-edit-batch-workspace?chat_id={chat_id}")
        assert isinstance(seeded, dict)
        workspace = Path(str(seeded["file_path"])).parent
        if behind == "cd":
            (workspace / SUBDIRECTORY).mkdir(exist_ok=True)

        sent = await chat.send_message(prompt, prompt)
        hint = str(sent.get("started", {}).get("chatId") or sent.get("submit", {}).get("chatId") or chat_id).strip()
        started = await chat.wait_stream_started(prompt, timeout_sec=120.0, chat_id_hint=hint or None)
        resolved = hint or str(started.get("chatId") or "").strip()
        assert resolved, f"Expected a chat id after the stream started: {started}"
        e2e_resource_ledger.register("chat", resolved)

        # The turn runs on the page that sent it, where the user answers the approval cards; the reload afterwards shows
        # what the chat stored.
        presses = await _drive_the_turn(chat, resolved, api_base, printed, approve=ask)
        await chat.navigate_to_chat(resolved, ui_base, timeout_sec=90.0)
        await _wait_until_rendered(chat, printed)

    steps = await _wait_stored(
        resolved,
        api_base,
        lambda found: bool(_refused(found, refusal)) if behind else any(_code(step) == program for step in found),
    )
    refused = _refused(steps, refusal)
    if ask:
        # The refusal comes after the user's approval: one card for the refused command, at least one more for what the
        # model sends instead.
        assert presses >= 2, f"the user was asked {presses} time(s); steps: {_outline(steps)}"
    if behind:
        assert refused, f"the bash tool never refused the command that does not stand alone: {_outline(steps)}"
        # A model that answers with the product without running anything would still show the number, so the program
        # must have run after the refusal.
        assert _python_steps_after(steps, refused[0]), f"no Python ran after the refusal: {_outline(steps)}"
    else:
        assert not refused, f"the bash tool refused the program that stands alone: {_outline(steps)}"
        assert all(step.get("status") != "error" for step in steps), f"a bash step failed: {_outline(steps)}"
        assert any(_code(step) == program for step in steps), f"the model never ran the program as written: {_outline(steps)}"
    if behind == "touch":
        assert (workspace / file_name).exists(), (
            f"{file_name} is missing from {workspace}: {sorted(p.name for p in workspace.iterdir())}"
        )
