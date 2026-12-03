"""Real-model checks of the subagent manager's queue: eight delegations of one message, five slots, three delegations waiting.

[INPUT]
- POST /api/v1/agents/agent-stream with the LITE model and an agent that hands eight chores to a worker type the request holds, one
  ``delegate_task_tool`` call per chore, all in one response (POS: the whole server path, a real provider call, the real delegation tool
  and subagent manager, the real shell tool, SSE back)
- POST /api/v1/agents/chats/{chat_id}/cancel, stop node only (POS: what the Stop button sends)
- A step program that holds every worker's shell step and logs every start and end (POS: ``tests/support/tool_order_probe.py``)

[OUTPUT]
- The stop node fails when more than five workers were announced with the slots full or one more after the Stop, when a shell step started
  after the Stop, when the turn is still streaming after the Stop, when a process of the turn is alive once it has ended, or when the chat
  does not store the turn as stopped by the user.
- The drain node fails when more than five workers were announced with the slots full, when the turn does not end by itself, when fewer
  than eight workers were announced or eight shell steps finished by its end, or when a delegation was refused, stopped or cut.
- Both fail, rather than pass, when no attempt had all eight delegations announced with five workers holding slots: nothing was checked then.

[POS]
The manager runs five children at a time and holds ten, so three of the eight delegations of one message wait for a slot
(``agent/sub_agents/_manager_spawn.py::SubagentSpawnMixin._run_in_slot``). The stream is told of a start when a child gets its slot, not
when it queues. The shell tool's calls are exclusive and start one at a time across the workers, so workers wait on each other's step while
they hold their slots: the slots stay full while the first step holds. A child that was cancelled while it waited must not start once a
slot frees, so the Stop ends the workers and starts none of the waiting ones; without a Stop the waiting ones start as slots free and all
eight come back.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.api.agent.utils import check_e2e_errors, get_lite_model_selection
from tests.support.marked_command_lines import processes_with_marker
from tests.support.real_model_workspace_turns import (
    create_yolo_agent,
    harness_workspace,
    holds_within,
    new_chat,
    stream_turn,
    turn_request,
)
from tests.support.tool_order_probe import (
    STEP_LOG_NAME,
    delegation_refusals_in,
    read_steps,
    started_tags,
    step_script,
    stored_stop_reason,
)

_CHORE_LETTERS = "ABCDEFGH"
_DELEGATE_TOOL = "delegate_task_tool"
_WORKER_TYPE = "chore_worker"
# The manager's concurrency slots: the delegations past them queue.
_SLOTS = 5
_STOP_HOLD_SECONDS = 120
_DRAIN_HOLD_SECONDS = 8
_SLOTS_FULL_WAIT_SECONDS = 60.0
# Long enough for a worker the manager should have held back to show itself, and short of the first step ending.
_QUEUE_SETTLE_SECONDS = 4.0
_STOP_DEADLINE_SECONDS = 30.0
_DRAIN_DEADLINE_SECONDS = 240.0
_SETTLE_SECONDS = 8.0
_MAX_ATTEMPTS = 3

_AGENT_SYSTEM_PROMPT = (
    f"You hand chores to workers with {_DELEGATE_TOOL} and never run a command yourself. When the user lists several chores, make one call "
    "per chore, all in the same response; never wait for one result before the next call and never combine chores into one call."
)
_WORKER_SYSTEM_PROMPT = (
    "You run the command your objective gives you, exactly as written, with bash_code_execute_tool, then say that it finished. "
    "You never run anything else."
)

pytestmark = [
    pytest.mark.usefixtures("stuck_turn_report"),
    pytest.mark.e2e,
    pytest.mark.skipif(not os.environ.get("LITE_API_KEY"), reason="E2E test requires LITE_API_KEY"),
    pytest.mark.timeout(600, method="thread"),
]


@dataclass(frozen=True)
class Turn:
    """A turn of eight delegations that has been sent; ``events`` fills in while it streams."""

    chat_id: str
    workspace: Path
    script: Path
    events: list[dict[str, object]]
    failures: list[Exception]
    worker: threading.Thread

    def shell_steps_started(self) -> int:
        """How many different workers have started their shell step."""
        return len(set(started_tags(self.workspace / STEP_LOG_NAME)))

    def shell_steps_finished(self) -> int:
        return len(read_steps(self.workspace / STEP_LOG_NAME))

    def workers_announced(self) -> int:
        return sum(1 for event in list(self.events) if event.get("type") == "subagent_start")

    def delegations_announced(self) -> int:
        calls = {
            event.get("tool_call_id")
            for event in list(self.events)
            if event.get("type") == "tasks_steps" and event.get("tool_name") == _DELEGATE_TOOL
        }
        return len(calls)

    def kill_leftovers(self) -> None:
        for pid in processes_with_marker(str(self.script)):
            os.kill(pid, signal.SIGKILL)


@dataclass(frozen=True)
class Outcome:
    """What a turn of eight delegations showed once five workers held the slots, and once it had ended."""

    delegations: int
    announced_with_slots_full: int
    shell_steps_with_slots_full: int
    announced_at_end: int
    shell_steps_started: int
    shell_steps_finished: int
    ended: bool
    alive: list[int]
    stop_reason: str | None
    refusals: list[str]
    event_types: dict[str, int]
    events: list[dict[str, object]] = field(repr=False)

    @property
    def conclusive(self) -> bool:
        """Whether all eight delegations were announced and five workers held the slots, so three delegations were waiting."""
        return self.delegations == len(_CHORE_LETTERS) and self.announced_with_slots_full >= _SLOTS


def _create_agent(client: TestClient) -> str:
    return create_yolo_agent(
        client, name="Delegation queue LIVE", system_prompt=_AGENT_SYSTEM_PROMPT, enabled_builtin_tools=("code_execute",)
    )


def _worker_types() -> dict[str, object]:
    return {
        _WORKER_TYPE: {
            "display_name": "Chore worker",
            "system_prompt": _WORKER_SYSTEM_PROMPT,
            "tools": ["bash_code_execute_tool"],
        }
    }


def _prompt(script: Path) -> str:
    calls = "\n".join(
        f"{number}. {_DELEGATE_TOOL}: mode single, agent_type {_WORKER_TYPE}, wait true, objective 'Run python3 {script} {letter}'"
        for number, letter in enumerate(_CHORE_LETTERS, start=1)
    )
    return (
        "Make these eight calls in your next response, all in the same response and in this order "
        f"(the manager runs them side by side):\n{calls}"
    )


def _send_turn(client: TestClient, agent_id: str, hold_seconds: float) -> Turn:
    """Send the eight delegations in a new chat; every worker's shell step holds for ``hold_seconds``."""
    chat_id = new_chat(client)
    workspace = asyncio.run(harness_workspace(chat_id))
    script = workspace / "step.py"
    script.write_text(step_script({letter: hold_seconds for letter in _CHORE_LETTERS}), encoding="utf-8")
    request = turn_request(_prompt(script), chat_id, get_lite_model_selection(), agent_id)
    request["ephemeralSubagents"] = _worker_types()
    events: list[dict[str, object]] = []
    failures: list[Exception] = []

    def stream() -> None:
        try:
            stream_turn(client, request, into=events)
        except Exception as error:  # re-raised on the test thread
            failures.append(error)

    worker = threading.Thread(target=stream, daemon=True)
    worker.start()
    return Turn(chat_id, workspace, script, events, failures, worker)


def _drive_one_turn(client: TestClient, agent_id: str, *, hold_seconds: float, stop: bool) -> Outcome:
    """Send the eight delegations, wait until five workers hold the slots, then press Stop or let the turn run to its end.

    A turn that cannot show the queue (the model made other calls than the eight, or the slots never filled) is stopped
    at once whatever ``stop`` says: waiting for its end would only cost time.
    """
    turn = _send_turn(client, agent_id, hold_seconds)
    try:
        holds_within(lambda: turn.workers_announced() >= _SLOTS, _SLOTS_FULL_WAIT_SECONDS)
        time.sleep(_QUEUE_SETTLE_SECONDS)
        announced_with_slots_full = turn.workers_announced()
        shell_steps_with_slots_full = turn.shell_steps_started()
        delegations = turn.delegations_announced()
        shows_the_queue = delegations == len(_CHORE_LETTERS) and announced_with_slots_full >= _SLOTS
        if stop or not shows_the_queue:
            cancelled = client.post(f"/api/v1/agents/chats/{turn.chat_id}/cancel")
            assert cancelled.status_code == 200, cancelled.text
        turn.worker.join(_STOP_DEADLINE_SECONDS if stop or not shows_the_queue else _DRAIN_DEADLINE_SECONDS)
        ended = not turn.worker.is_alive()
        time.sleep(_SETTLE_SECONDS if stop else 2.0)
        if turn.failures:
            raise turn.failures[0]
        messages = client.get(f"/api/v1/chats/{turn.chat_id}/messages").json()["data"]["messages"]
        return Outcome(
            delegations=delegations,
            announced_with_slots_full=announced_with_slots_full,
            shell_steps_with_slots_full=shell_steps_with_slots_full,
            announced_at_end=turn.workers_announced(),
            shell_steps_started=turn.shell_steps_started(),
            shell_steps_finished=turn.shell_steps_finished(),
            ended=ended,
            alive=processes_with_marker(str(turn.script)),
            stop_reason=stored_stop_reason(messages),
            refusals=delegation_refusals_in(json.dumps(messages, ensure_ascii=False)),
            event_types=dict(Counter(str(event.get("type")) for event in turn.events)),
            events=turn.events,
        )
    finally:
        turn.kill_leftovers()


def _conclusive_outcome(client: TestClient, *, mode: str, hold_seconds: float, stop: bool) -> Outcome:
    """The first attempt that showed the queue; the test fails, rather than passes, when none did."""
    agent_id = _create_agent(client)
    inconclusive: list[Outcome] = []
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        outcome = _drive_one_turn(client, agent_id, hold_seconds=hold_seconds, stop=stop)
        print(f"E2E_DELEGATION_QUEUE_{mode}: attempt={attempt} {outcome}", flush=True)
        check_e2e_errors(outcome.events)
        if outcome.conclusive:
            return outcome
        inconclusive.append(outcome)
    pytest.fail(
        "no attempt had all eight delegations announced with five workers holding the slots: "
        f"{[(o.delegations, o.announced_with_slots_full, o.event_types) for o in inconclusive]}"
    )


def test_a_stop_while_eight_delegations_queue_starts_none_of_the_three_that_wait(client: TestClient) -> None:
    outcome = _conclusive_outcome(client, mode="stop", hold_seconds=_STOP_HOLD_SECONDS, stop=True)

    assert outcome.announced_with_slots_full == _SLOTS, f"{outcome.announced_with_slots_full} workers announced, the manager has {_SLOTS} slots"
    assert outcome.announced_at_end == outcome.announced_with_slots_full, f"a worker was announced after Stop: {outcome}"
    assert outcome.shell_steps_started == outcome.shell_steps_with_slots_full, f"a shell step started after Stop: {outcome}"
    assert outcome.ended, f"the turn was still streaming {_STOP_DEADLINE_SECONDS}s after Stop"
    assert outcome.alive == [], f"processes of the turn still alive after it ended: {outcome.alive}"
    assert outcome.stop_reason == "user_cancelled", f"stored stop reason: {outcome.stop_reason}"


def test_the_three_delegations_that_wait_for_a_slot_run_once_a_slot_frees(client: TestClient) -> None:
    outcome = _conclusive_outcome(client, mode="drain", hold_seconds=_DRAIN_HOLD_SECONDS, stop=False)

    assert outcome.announced_with_slots_full == _SLOTS, f"{outcome.announced_with_slots_full} workers announced, the manager has {_SLOTS} slots"
    assert outcome.ended, f"the turn did not end within {_DRAIN_DEADLINE_SECONDS}s: {outcome}"
    assert outcome.refusals == [], f"a delegation was refused, stopped or cut: {outcome}"
    assert outcome.announced_at_end == len(_CHORE_LETTERS), f"the waiting delegations did not all start: {outcome}"
    assert outcome.shell_steps_finished == len(_CHORE_LETTERS), f"not every worker's shell step finished: {outcome}"
    assert outcome.alive == [], f"processes of the turn still alive after it ended: {outcome.alive}"
