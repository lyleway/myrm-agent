"""Real-model checks of the subagent manager's queue and in-flight limit: eight and twelve delegations in one message.

[INPUT]
- POST /api/v1/agents/agent-stream with the LITE model and an agent that hands its chores to a worker type the request holds, one
  ``delegate_task_tool`` call per chore, all in one response (POS: the whole server path, a real provider call, the real delegation tool
  and subagent manager, the real shell tool, SSE back)
- POST /api/v1/agents/chats/{chat_id}/cancel, stop node only (POS: what the Stop button sends)
- A step program that holds every worker's shell step and logs every start and end (POS: ``tests/support/tool_order_probe.py``)

[OUTPUT]
- The stop node fails when more than five workers were announced with the slots full or one more after the Stop, when a shell step started
  after the Stop, when the turn is still streaming after the Stop, when a process of the turn is alive once it has ended, when the chat
  does not store the turn as stopped by the user, when anything was appended to the chat after the stopped turn (a settlement notice of
  a stopped worker), or when the server's list of the chat's subagents (what the page's dashboard reads) is not eight cancelled ones
  once the Stop has settled: a worker the Stop interrupted must not read as finished.
- The drain node fails when more than five workers were announced with the slots full, when the turn does not end by itself, when fewer
  than eight workers were announced or eight shell steps finished by its end, when a delegation was refused, stopped or cut, or when the
  server's list of the chat's subagents is not eight completed ones.
- The limit node fails when more than five workers were announced with the slots full, when the turn does not end by itself, when fewer
  than the two delegations over the in-flight limit came back turned away, when a delegation came back refused for another reason than
  the limit's although no worker had its chore (a turned-away delegation sent again that the repeat guard blocked would be one; a chore
  sent a second time after a worker took it is blocked rightly), when the delegations that came back taken are not as many as the workers
  announced, when fewer than ten workers were announced, when a worker's shell step did not finish, or when
  the server's list of the chat's subagents has one still running or not as many completed ones as workers announced. A turned-away
  delegation the model sends again while the slots are still full is turned away once more, and one sent again later is taken: how
  often the model sends again is its own, so the node counts the refusals and what they leave, not a fixed number of them.
- The detached node (the delegations do not wait for their workers) fails when more than five workers were announced with the slots full,
  when the turn does not end by itself, when a delegation was refused, stopped or cut, when fewer than eight workers were announced or
  eight shell steps finished once the workers had their time to end (a step the turn's end cut off while the others ran on), or when the
  server's list of the chat's subagents is not eight completed ones.
- Each fails, rather than passes, when no attempt had all of the turn's delegations announced with five workers holding slots: nothing was
  checked then.

[POS]
The manager runs five children at a time and holds ten, so three of the eight delegations of one message wait for a slot
(``agent/sub_agents/_manager_spawn.py::SubagentSpawnMixin._run_in_slot``) and the eleventh and twelfth of twelve are turned away
(``agent/sub_agents/manager.py::SubagentManager._validate_capacity``). The stream is told of a start when a child gets its slot, not
when it queues. The shell tool's calls are exclusive and start one at a time across the workers, so workers wait on each other's step while
they hold their slots: the slots stay full while the first step holds. A child that was cancelled while it waited must not start once a
slot frees, so the Stop ends the workers and starts none of the waiting ones; without a Stop the waiting ones start as slots free and all
eight come back. A delegation turned away for lack of room never ran, so sending it again is not a repeat. A delegation that does not wait
returns its receipt at once and its worker goes on once the turn is over, the waiting ones starting long after it.
"""

from __future__ import annotations

import asyncio
import json
import logging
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
from tests.support.delegation_chores import AGENT_SYSTEM_PROMPT, DELEGATE_TOOL, chore_prompt, worker_types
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
    DELEGATION_TAKEN,
    STEP_LOG_NAME,
    delegation_calls_in,
    delegation_refusals_in,
    delegations_blocked_without_a_worker,
    read_steps,
    started_tags,
    step_script,
    stored_stop_reason,
)

_CHORE_LETTERS = "ABCDEFGH"
_OVER_LIMIT_LETTERS = "ABCDEFGHIJKL"
# The manager's concurrency slots: the delegations past them queue.
_SLOTS = 5
# The manager's in-flight limit: a delegation past it is turned away, with this in its receipt.
_IN_FLIGHT_LIMIT = 10
_LIMIT_PHRASE = "Active child limit exceeded"
_STOP_HOLD_SECONDS = 120
_DRAIN_HOLD_SECONDS = 8
_SLOTS_FULL_WAIT_SECONDS = 60.0
# Long enough for a worker the manager should have held back to show itself, and short of the first step ending.
_QUEUE_SETTLE_SECONDS = 4.0
_STOP_DEADLINE_SECONDS = 30.0
_DRAIN_DEADLINE_SECONDS = 240.0
_LIMIT_DEADLINE_SECONDS = 360.0
# What detached workers are given, once the turn has ended, to end their shell steps one after the other.
_WORKERS_END_SECONDS = 240.0
_SETTLE_SECONDS = 8.0
_MAX_ATTEMPTS = 3

_LIMIT_AGENT_SYSTEM_PROMPT = (
    f"{AGENT_SYSTEM_PROMPT} When a call comes back refused because too many subagents are running, make that call again, with the same "
    "arguments, once the other results are in."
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
            if event.get("type") == "tasks_steps" and event.get("tool_name") == DELEGATE_TOOL
        }
        return len(calls)

    def kill_leftovers(self) -> None:
        for pid in processes_with_marker(str(self.script)):
            os.kill(pid, signal.SIGKILL)


@dataclass(frozen=True)
class Outcome:
    """What a turn of delegations showed once five workers held the slots, and once it had ended."""

    chores: int
    delegations: int
    delegations_at_end: int
    announced_with_slots_full: int
    shell_steps_with_slots_full: int
    announced_at_end: int
    shell_steps_started: int
    shell_steps_finished: int
    ended: bool
    alive: list[int]
    stop_reason: str | None
    refusals: list[str]
    # The chore and the receipt of each stored delegation, in the order of the calls: shows which were turned away and which were blocked.
    calls: list[tuple[str, str]]
    # The roles of the stored messages after the turn's last answer: a settlement notice of a stopped worker would be one.
    appended_after_the_turn: list[str]
    # How the server's list of the chat's subagents (what the page's dashboard reads) counts them by status, once the turn has settled.
    subagent_statuses: dict[str, int]
    # The start of each listed worker's final reply: what a worker says of a shell step that did not end.
    worker_replies: list[str]
    event_types: dict[str, int]
    events: list[dict[str, object]] = field(repr=False)

    @property
    def conclusive(self) -> bool:
        """Whether all the chores were announced as delegations and five workers held the slots, so the rest were waiting."""
        return self.delegations == self.chores and self.announced_with_slots_full >= _SLOTS


def _subagent_rows(client: TestClient, chat_id: str) -> list[dict[str, object]]:
    """What the server lists for the chat's subagents (what the page's dashboard reads)."""
    reply = client.get(f"/api/v1/chats/{chat_id}/subagents")
    assert reply.status_code == 200, reply.text
    return list(reply.json()["data"])


def _any_running(client: TestClient, chat_id: str) -> bool:
    return any(row.get("status") == "running" for row in _subagent_rows(client, chat_id))


def _create_agent(client: TestClient, system_prompt: str) -> str:
    return create_yolo_agent(
        client, name="Delegation queue LIVE", system_prompt=system_prompt, enabled_builtin_tools=("code_execute",)
    )


@dataclass(frozen=True)
class Scenario:
    """One node's turn: the chores it hands out, how long every shell step holds, whether a delegation waits for its worker, and how the
    turn is meant to end."""

    mode: str
    letters: str
    hold_seconds: float
    stop: bool
    wait: bool = True
    system_prompt: str = AGENT_SYSTEM_PROMPT
    end_deadline_seconds: float = _DRAIN_DEADLINE_SECONDS


_STOP = Scenario("stop", _CHORE_LETTERS, _STOP_HOLD_SECONDS, stop=True)
_DRAIN = Scenario("drain", _CHORE_LETTERS, _DRAIN_HOLD_SECONDS, stop=False)
_DETACHED = Scenario("detached", _CHORE_LETTERS, _DRAIN_HOLD_SECONDS, stop=False, wait=False)
_LIMIT = Scenario(
    "limit",
    _OVER_LIMIT_LETTERS,
    _DRAIN_HOLD_SECONDS,
    stop=False,
    system_prompt=_LIMIT_AGENT_SYSTEM_PROMPT,
    end_deadline_seconds=_LIMIT_DEADLINE_SECONDS,
)


def _send_turn(client: TestClient, agent_id: str, scenario: Scenario) -> Turn:
    """Send the scenario's delegations in a new chat; every worker's shell step holds for the scenario's ``hold_seconds``."""
    chat_id = new_chat(client)
    workspace = asyncio.run(harness_workspace(chat_id))
    script = workspace / "step.py"
    script.write_text(step_script({letter: scenario.hold_seconds for letter in scenario.letters}), encoding="utf-8")
    request = turn_request(
        chore_prompt(script, scenario.letters, wait=scenario.wait), chat_id, get_lite_model_selection(), agent_id
    )
    request["ephemeralSubagents"] = worker_types()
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


def _drive_one_turn(client: TestClient, agent_id: str, scenario: Scenario) -> Outcome:
    """Send the scenario's delegations, wait until five workers hold the slots, then press Stop or let the turn run to its end.

    A turn that cannot show the queue (the model made other calls than the scenario's, or the slots never filled) is stopped
    at once whatever the scenario says: waiting for its end would only cost time.
    """
    turn = _send_turn(client, agent_id, scenario)
    chores = len(scenario.letters)
    try:
        holds_within(lambda: turn.workers_announced() >= _SLOTS, _SLOTS_FULL_WAIT_SECONDS)
        time.sleep(_QUEUE_SETTLE_SECONDS)
        announced_with_slots_full = turn.workers_announced()
        shell_steps_with_slots_full = turn.shell_steps_started()
        delegations = turn.delegations_announced()
        shows_the_queue = delegations == chores and announced_with_slots_full >= _SLOTS
        if scenario.stop or not shows_the_queue:
            cancelled = client.post(f"/api/v1/agents/chats/{turn.chat_id}/cancel")
            assert cancelled.status_code == 200, cancelled.text
        turn.worker.join(_STOP_DEADLINE_SECONDS if scenario.stop or not shows_the_queue else scenario.end_deadline_seconds)
        ended = not turn.worker.is_alive()
        if ended and shows_the_queue and not scenario.wait:
            # The turn ends once every receipt is in; the workers go on without it, one shell step after the other.
            holds_within(
                lambda: turn.shell_steps_finished() == chores and not _any_running(client, turn.chat_id), _WORKERS_END_SECONDS
            )
        time.sleep(_SETTLE_SECONDS if scenario.stop else 2.0)
        if turn.failures:
            raise turn.failures[0]
        messages = client.get(f"/api/v1/chats/{turn.chat_id}/messages").json()["data"]["messages"]
        last_answer = max((index for index, message in enumerate(messages) if message.get("role") == "assistant"), default=-1)
        subagents = _subagent_rows(client, turn.chat_id)
        return Outcome(
            chores=chores,
            delegations=delegations,
            delegations_at_end=turn.delegations_announced(),
            announced_with_slots_full=announced_with_slots_full,
            shell_steps_with_slots_full=shell_steps_with_slots_full,
            announced_at_end=turn.workers_announced(),
            shell_steps_started=turn.shell_steps_started(),
            shell_steps_finished=turn.shell_steps_finished(),
            ended=ended,
            alive=processes_with_marker(str(turn.script)),
            stop_reason=stored_stop_reason(messages),
            refusals=delegation_refusals_in(json.dumps(messages, ensure_ascii=False)),
            calls=delegation_calls_in(messages),
            appended_after_the_turn=[str(message.get("role")) for message in messages[last_answer + 1 :]],
            subagent_statuses=dict(Counter(str(row.get("status")) for row in subagents)),
            worker_replies=[str(row.get("result"))[:100] for row in subagents],
            event_types=dict(Counter(str(event.get("type")) for event in turn.events)),
            events=turn.events,
        )
    finally:
        turn.kill_leftovers()


def _conclusive_outcome(client: TestClient, scenario: Scenario) -> Outcome:
    """The first attempt that showed the queue; the test fails, rather than passes, when none did."""
    agent_id = _create_agent(client, scenario.system_prompt)
    inconclusive: list[Outcome] = []
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        outcome = _drive_one_turn(client, agent_id, scenario)
        print(f"E2E_DELEGATION_QUEUE_{scenario.mode}: attempt={attempt} {outcome}", flush=True)
        check_e2e_errors(outcome.events)
        if outcome.conclusive:
            return outcome
        inconclusive.append(outcome)
    pytest.fail(
        f"no attempt had all {len(scenario.letters)} delegations announced with five workers holding the slots: "
        f"{[(o.delegations, o.announced_with_slots_full, o.event_types) for o in inconclusive]}"
    )


def test_a_stop_while_eight_delegations_queue_starts_none_of_the_three_that_wait(client: TestClient) -> None:
    outcome = _conclusive_outcome(client, _STOP)

    assert outcome.announced_with_slots_full == _SLOTS, (
        f"{outcome.announced_with_slots_full} workers announced, the manager has {_SLOTS} slots"
    )
    assert outcome.announced_at_end == outcome.announced_with_slots_full, f"a worker was announced after Stop: {outcome}"
    assert outcome.shell_steps_started == outcome.shell_steps_with_slots_full, f"a shell step started after Stop: {outcome}"
    assert outcome.ended, f"the turn was still streaming {_STOP_DEADLINE_SECONDS}s after Stop"
    assert outcome.alive == [], f"processes of the turn still alive after it ended: {outcome.alive}"
    assert outcome.stop_reason == "user_cancelled", f"stored stop reason: {outcome.stop_reason}"
    assert outcome.appended_after_the_turn == [], (
        f"the chat got {outcome.appended_after_the_turn} after the stopped turn: {outcome}"
    )
    assert set(outcome.subagent_statuses) == {"cancelled"}, f"the server's list of subagents after Stop: {outcome}"


def test_the_three_delegations_that_wait_for_a_slot_run_once_a_slot_frees(client: TestClient) -> None:
    outcome = _conclusive_outcome(client, _DRAIN)

    assert outcome.announced_with_slots_full == _SLOTS, (
        f"{outcome.announced_with_slots_full} workers announced, the manager has {_SLOTS} slots"
    )
    assert outcome.ended, f"the turn did not end within {_DRAIN.end_deadline_seconds}s: {outcome}"
    assert outcome.refusals == [], f"a delegation was refused, stopped or cut: {outcome}"
    assert outcome.announced_at_end == len(_CHORE_LETTERS), f"the waiting delegations did not all start: {outcome}"
    assert outcome.shell_steps_finished == len(_CHORE_LETTERS), f"not every worker's shell step finished: {outcome}"
    assert outcome.subagent_statuses == {"completed": len(_CHORE_LETTERS)}, f"the server's list of subagents: {outcome}"
    assert outcome.alive == [], f"processes of the turn still alive after it ended: {outcome.alive}"


def test_two_of_twelve_delegations_are_turned_away_past_the_in_flight_limit_and_the_ten_taken_all_run(client: TestClient) -> None:
    outcome = _conclusive_outcome(client, _LIMIT)
    receipts = [receipt for _, receipt in outcome.calls]
    turned_away = receipts.count(_LIMIT_PHRASE)
    taken = receipts.count(DELEGATION_TAKEN)

    assert outcome.announced_with_slots_full == _SLOTS, (
        f"{outcome.announced_with_slots_full} workers announced, the manager has {_SLOTS} slots"
    )
    assert outcome.ended, f"the turn did not end within {_LIMIT.end_deadline_seconds}s: {outcome}"
    assert len(receipts) == outcome.delegations_at_end, f"the chat stores {len(receipts)} delegations: {outcome}"
    assert turned_away >= outcome.chores - _IN_FLIGHT_LIMIT, (
        f"{turned_away} delegations came back turned away, {outcome.chores - _IN_FLIGHT_LIMIT} are over the limit: {outcome}"
    )
    # Every delegation that came back taken got a worker, the ones sent again after a refusal included.
    assert outcome.announced_at_end == taken, (
        f"{taken} delegations were taken, {outcome.announced_at_end} workers announced: {outcome}"
    )
    blocked = delegations_blocked_without_a_worker(outcome.calls, turned_away=_LIMIT_PHRASE)
    assert not blocked, f"{blocked} were refused for another reason than the limit, though no worker had their chore: {outcome}"
    assert outcome.announced_at_end >= _IN_FLIGHT_LIMIT, f"fewer than {_IN_FLIGHT_LIMIT} workers ran: {outcome}"
    assert outcome.shell_steps_finished == outcome.announced_at_end, f"not every worker's shell step finished: {outcome}"
    assert outcome.subagent_statuses.get("running", 0) == 0, f"the server still lists subagents as running: {outcome}"
    assert outcome.subagent_statuses.get("completed", 0) == outcome.announced_at_end, f"the server's list of subagents: {outcome}"
    assert outcome.alive == [], f"processes of the turn still alive after it ended: {outcome.alive}"


def test_detached_workers_run_their_shell_steps_to_the_end_after_the_turn_that_made_them_has_ended(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    # The run's workers share one shell, so a failure carries what the executor logged of closing a shell: closing it ends the step of the
    # worker that runs in it.
    caplog.set_level(logging.INFO, logger="myrm_agent_harness.toolkits.code_execution")
    outcome = _conclusive_outcome(client, _DETACHED)

    assert outcome.announced_with_slots_full == _SLOTS, (
        f"{outcome.announced_with_slots_full} workers announced, the manager has {_SLOTS} slots"
    )
    assert outcome.ended, f"the turn did not end within {_DETACHED.end_deadline_seconds}s: {outcome}"
    assert outcome.refusals == [], f"a delegation was refused, stopped or cut: {outcome}"
    # The stream is over when the waiting workers start, so it announces five; the steps and the server's list count all eight.
    assert outcome.shell_steps_started == len(_CHORE_LETTERS), f"the waiting delegations did not all start: {outcome}"
    assert outcome.shell_steps_finished == len(_CHORE_LETTERS), f"a worker's shell step was cut off: {outcome}"
    assert outcome.subagent_statuses == {"completed": len(_CHORE_LETTERS)}, f"the server's list of subagents: {outcome}"
    assert outcome.alive == [], f"processes of the turn still alive after it ended: {outcome.alive}"
