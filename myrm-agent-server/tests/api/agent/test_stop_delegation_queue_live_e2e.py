"""Real-model check that a Stop pressed while five delegated workers run and three more wait for a slot starts none of the three.

[INPUT]
- POST /api/v1/agents/agent-stream with the LITE model and an agent that hands eight chores to a worker type the request holds, one
  ``delegate_task_tool`` call per chore, all in one response (POS: the whole server path, a real provider call, the real delegation tool
  and subagent manager, the real shell tool, SSE back)
- POST /api/v1/agents/chats/{chat_id}/cancel once five workers hold their shell step (POS: what the Stop button sends)
- A step program that holds every worker's shell step for two minutes and logs every start (POS: ``tests/support/tool_order_probe.py``)

[OUTPUT]
- Fails when more than five workers were running or announced when the Stop was pressed, when a worker or an announcement came after
  the Stop, when the turn is still streaming after the Stop, when a process of the turn is alive once it has ended, or when the chat does
  not store the turn as stopped by the user. Fails, rather than passes, when no attempt had all eight delegations announced with five
  workers running: nothing was checked then.

[POS]
The manager runs five children at a time and holds ten, so three of the eight delegations of one message wait for a slot
(``agent/sub_agents/_manager_spawn.py::SubagentSpawnMixin._run_in_slot``). The stream is told of a start when a child gets its slot, not when it
queues. A child that was cancelled while it waited must not start once a slot frees: the Stop ends the five running workers, and a
queued worker that still started would run a shell step for a turn the user had stopped.
"""

from __future__ import annotations

import asyncio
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
from tests.support.tool_order_probe import STEP_LOG_NAME, started_tags, step_script, stored_stop_reason

_CHORE_LETTERS = "ABCDEFGH"
_DELEGATE_TOOL = "delegate_task_tool"
_WORKER_TYPE = "chore_worker"
# The manager's concurrency slots: the delegations past them queue.
_SLOTS = 5
_SHELL_STEP_HOLD_SECONDS = 120
_WORKERS_WAIT_SECONDS = 100.0
# Long enough for a worker the manager should have held back to show itself.
_QUEUE_SETTLE_SECONDS = 4.0
_STOP_DEADLINE_SECONDS = 30.0
_SETTLE_SECONDS = 8.0
_MAX_ATTEMPTS = 3
# The longest an attempt can take: the workers never fill the slots, then the Stop, the wait for the stream to end, the settle and the read-back.
_ATTEMPT_SECONDS = _WORKERS_WAIT_SECONDS + _QUEUE_SETTLE_SECONDS + _STOP_DEADLINE_SECONDS + _SETTLE_SECONDS + 15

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
    pytest.mark.timeout(int(_MAX_ATTEMPTS * _ATTEMPT_SECONDS), method="thread"),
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
class StoppedTurn:
    """What a turn of eight delegations showed once the Stop had been pressed on it."""

    delegations: int
    running_at_stop: int
    announced_at_stop: int
    running_after: int
    announced_after: int
    alive: list[int]
    stop_reason: str | None
    event_types: dict[str, int]
    events: list[dict[str, object]] = field(repr=False)

    @property
    def conclusive(self) -> bool:
        """Whether all eight delegations were announced and the workers filled the slots, so some delegations were waiting at the Stop."""
        return self.delegations == len(_CHORE_LETTERS) and self.running_at_stop >= _SLOTS


def _create_agent(client: TestClient) -> str:
    return create_yolo_agent(
        client, name="Stop delegation LIVE", system_prompt=_AGENT_SYSTEM_PROMPT, enabled_builtin_tools=("code_execute",)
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


def _send_turn(client: TestClient, agent_id: str) -> Turn:
    """Send the eight delegations in a new chat; every worker's shell step holds for two minutes."""
    chat_id = new_chat(client)
    workspace = asyncio.run(harness_workspace(chat_id))
    script = workspace / "step.py"
    script.write_text(step_script({letter: _SHELL_STEP_HOLD_SECONDS for letter in _CHORE_LETTERS}), encoding="utf-8")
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


def _stop_one_turn(client: TestClient, agent_id: str) -> StoppedTurn:
    """Send the eight delegations, press Stop once the workers fill the slots, and read what the turn left behind."""
    turn = _send_turn(client, agent_id)
    try:
        if holds_within(lambda: turn.shell_steps_started() >= _SLOTS, _WORKERS_WAIT_SECONDS):
            time.sleep(_QUEUE_SETTLE_SECONDS)
        running_at_stop = turn.shell_steps_started()
        announced_at_stop = turn.workers_announced()
        delegations = turn.delegations_announced()
        cancelled = client.post(f"/api/v1/agents/chats/{turn.chat_id}/cancel")
        assert cancelled.status_code == 200, cancelled.text
        turn.worker.join(_STOP_DEADLINE_SECONDS)
        assert not turn.worker.is_alive(), f"the turn was still streaming {_STOP_DEADLINE_SECONDS}s after Stop"
        time.sleep(_SETTLE_SECONDS)
        if turn.failures:
            raise turn.failures[0]
        messages = client.get(f"/api/v1/chats/{turn.chat_id}/messages").json()["data"]["messages"]
        return StoppedTurn(
            delegations=delegations,
            running_at_stop=running_at_stop,
            announced_at_stop=announced_at_stop,
            running_after=turn.shell_steps_started(),
            announced_after=turn.workers_announced(),
            alive=processes_with_marker(str(turn.script)),
            stop_reason=stored_stop_reason(messages),
            event_types=dict(Counter(str(event.get("type")) for event in turn.events)),
            events=turn.events,
        )
    finally:
        turn.kill_leftovers()


def test_a_stop_while_eight_delegations_queue_starts_none_of_the_three_that_wait(client: TestClient) -> None:
    agent_id = _create_agent(client)
    inconclusive: list[StoppedTurn] = []
    for _ in range(_MAX_ATTEMPTS):
        turn = _stop_one_turn(client, agent_id)
        check_e2e_errors(turn.events)
        if turn.conclusive:
            break
        inconclusive.append(turn)
    else:
        pytest.fail(
            "no attempt had all eight delegations announced with five workers running when Stop was pressed: "
            f"{[(t.delegations, t.running_at_stop, t.announced_at_stop, t.event_types) for t in inconclusive]}"
        )

    assert turn.running_at_stop == _SLOTS, f"{turn.running_at_stop} workers ran at once, the manager has {_SLOTS} slots: {turn}"
    assert turn.announced_at_stop == _SLOTS, f"{turn.announced_at_stop} workers were announced before Stop, not {_SLOTS}: {turn}"
    assert turn.running_after == turn.running_at_stop, f"a worker started after Stop: {turn}"
    assert turn.announced_after == turn.announced_at_stop, f"a worker was announced after Stop: {turn}"
    assert turn.alive == [], f"processes of the turn still alive after it ended: {turn.alive}"
    assert turn.stop_reason == "user_cancelled", f"stored stop reason: {turn.stop_reason}"
