"""Real-model checks of what a delegation's receipt does to the turn, with workers that run real shell steps.

[INPUT]
- POST /api/v1/agents/agent-stream with the LITE model and an agent that hands chores to a worker type the request holds, through
  ``delegate_task_tool`` (POS: the whole server path, a real provider call, the real delegation tool, the real executor and loop guard,
  the real subagent manager, the real shell tool, SSE back)
- A step program that holds every worker's shell step and logs every start and end (POS: ``tests/support/tool_order_probe.py``)

[OUTPUT]
- The blocking node fails when the delegation does not come back with the worker's reply, when it comes back refused, stopped or cut,
  when a shell step of the worker ran other than once to its end, when the turn does not end by itself, or when the delegation ended
  inside the executor's call deadline (nothing was checked then).
- The detached node fails when fewer than four delegations were made or four workers announced, when a delegation was refused, stopped
  or cut, when the turn does not end with the agent's answer, or when a worker's shell step did not finish after the turn ended.
  It fails, rather than passes, when no attempt made the fourth call after the first three had their receipts: nothing was checked then.

[POS]
Two things a delegation's receipt used to do to a turn. The executor cut a call that ran past its deadline and sent it again, and the
resend was refused as a repeat, so a blocking delegation of a worker that ran longer than that came back as an error although the worker
went on (``agent/middlewares/tooling/_tool_helpers/timeouts.py::SELF_TIMED_TOOLS`` now leaves the wait to the worker). The loop guard rated
the receipt of a detached delegation as a failure, so the fourth call after three receipts was stopped as a run of failures
(``agent/security/guards/loop_guard/suggestions/core.py::evaluate_success_level``). The workers here are real: each runs the shell
steps its objective names, so the blocking worker takes longer than the executor's deadline for real, and the detached workers go on
after the turn that started them has ended.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import threading
import time
import uuid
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
    BASH_STEP_KEY,
    STEP_LOG_NAME,
    delegation_refusals_in,
    read_steps,
    started_tags,
    step_script,
)

_DELEGATE_TOOL = "delegate_task_tool"
_WORKER_TYPE = "chore_worker"
# The executor's deadline for a call that does not time itself: a blocking delegation that outlasts it was cut.
_EXECUTOR_DEADLINE_SECONDS = 60.0
# Each of the blocking worker's two steps stays inside the shell tool's own timeout; the two together outlast the executor's deadline.
_BLOCKING_LETTERS = ("A", "B")
_BLOCKING_STEP_SECONDS = 40.0
_DETACHED_LETTERS = "ABCD"
_DETACHED_STEP_SECONDS = 3.0
# A model call takes longer than this and a receipt is back at once: calls this far apart come from different model responses.
_ROUND_GAP_SECONDS = 1.5
_BLOCKING_DEADLINE_SECONDS = 330.0
_DETACHED_DEADLINE_SECONDS = 240.0
_WORKERS_END_SECONDS = 120.0
_BLOCKING_ATTEMPTS = 2
_DETACHED_ATTEMPTS = 3

pytestmark = [
    pytest.mark.usefixtures("stuck_turn_report"),
    pytest.mark.e2e,
    pytest.mark.skipif(not os.environ.get("LITE_API_KEY"), reason="E2E test requires LITE_API_KEY"),
    pytest.mark.timeout(900, method="thread"),
]


class _TimedEvents(list[dict[str, object]]):
    """The events of a stream, each with the time it reached the test."""

    def __init__(self) -> None:
        super().__init__()
        self.arrivals: list[float] = []

    def append(self, event: dict[str, object]) -> None:
        self.arrivals.append(time.monotonic())
        super().append(event)


@dataclass(frozen=True)
class Run:
    """A turn that has been sent; ``events`` fills in while it streams, and ``ended_at`` when the stream is over."""

    chat_id: str
    script: Path
    events: _TimedEvents
    failures: list[Exception]
    ended_at: list[float]
    thread: threading.Thread

    @property
    def log(self) -> Path:
        return self.script.with_name(STEP_LOG_NAME)

    def _timed(self) -> list[tuple[dict[str, object], float]]:
        return list(zip(list(self.events), list(self.events.arrivals), strict=False))

    def delegation_times(self) -> list[float]:
        """When the first event of each ``delegate_task_tool`` call the model made reached the test, in the order of the calls."""
        first: dict[str, float] = {}
        for event, arrived in self._timed():
            call_id = event.get("tool_call_id")
            if event.get("type") == "tasks_steps" and event.get("tool_name") == _DELEGATE_TOOL and isinstance(call_id, str):
                first.setdefault(call_id, arrived)
        return list(first.values())

    def worker_start_times(self) -> list[float]:
        """When the start of each worker reached the test."""
        return [arrived for event, arrived in self._timed() if event.get("type") == "subagent_start"]

    def finish(self, client: TestClient, deadline_seconds: float) -> bool:
        """Wait for the stream to end; a turn that does not is stopped. Returns whether it ended by itself."""
        self.thread.join(deadline_seconds)
        ended = not self.thread.is_alive()
        if not ended:
            client.post(f"/api/v1/agents/chats/{self.chat_id}/cancel")
            self.thread.join(30.0)
        if self.failures:
            raise self.failures[0]
        return ended

    def kill_leftovers(self) -> None:
        for pid in processes_with_marker(str(self.script)):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)


def _agent(client: TestClient, system_prompt: str) -> str:
    return create_yolo_agent(
        client, name="Delegation receipts LIVE", system_prompt=system_prompt, enabled_builtin_tools=("code_execute",)
    )


def _send(client: TestClient, agent_id: str, message: str, pauses: dict[str, float], worker_prompt: str) -> Run:
    """Send ``message`` (``{script}`` stands for the step program, which pauses as ``pauses`` says) in a new chat, to a worker type that
    follows ``worker_prompt``."""
    chat_id = new_chat(client)
    workspace = asyncio.run(harness_workspace(chat_id))
    script = workspace / "step.py"
    script.write_text(step_script(pauses), encoding="utf-8")
    request = turn_request(message.replace("{script}", str(script)), chat_id, get_lite_model_selection(), agent_id)
    request["ephemeralSubagents"] = {
        _WORKER_TYPE: {"display_name": "Chore worker", "system_prompt": worker_prompt, "tools": [BASH_STEP_KEY]},
    }
    events = _TimedEvents()
    failures: list[Exception] = []
    ended_at: list[float] = []

    def stream() -> None:
        try:
            stream_turn(client, request, into=events)
        except Exception as error:  # re-raised on the test thread
            failures.append(error)
        finally:
            ended_at.append(time.monotonic())

    thread = threading.Thread(target=stream, daemon=True)
    thread.start()
    return Run(chat_id, script, events, failures, ended_at, thread)


def _stored(client: TestClient, chat_id: str) -> tuple[str, str]:
    """The newest assistant answer of the chat, and everything the chat stored of the turn as one text (for the receipts' phrases)."""
    messages = client.get(f"/api/v1/chats/{chat_id}/messages").json()["data"]["messages"]
    answers = [m for m in messages if isinstance(m, dict) and m.get("role") == "assistant"]
    reply = str(answers[-1].get("content") or answers[-1].get("message") or "") if answers else ""
    return reply.strip(), json.dumps(messages, ensure_ascii=False)


@dataclass(frozen=True)
class BlockingOutcome:
    """What a turn with one blocking delegation of a slow worker left behind."""

    ended: bool
    delegations: int
    workers: int
    started: list[str]
    finished: list[str]
    refusals: list[str]
    reply: str
    reply_has_worker_code: bool
    delegation_seconds: float
    alive: list[int]
    events: list[dict[str, object]] = field(repr=False)

    @property
    def conclusive(self) -> bool:
        return self.delegations == 1 and self.workers == 1


def _blocking_turn(client: TestClient) -> BlockingOutcome:
    code = f"WORKER-DONE-{uuid.uuid4().hex[:6]}"
    agent_id = _agent(
        client,
        f"You hand chores to workers with {_DELEGATE_TOOL} and never run a command yourself. You wait for a delegation's result, "
        "then answer with the worker's reply and nothing else.",
    )
    first, second = _BLOCKING_LETTERS
    message = (
        f"Make this one call in your next response: {_DELEGATE_TOOL}: mode single, agent_type {_WORKER_TYPE}, wait true, objective "
        f"'Run python3 {{script}} {first}; when that has finished, run python3 {{script}} {second}'. "
        "When the result is back, answer with the worker's reply and nothing else."
    )
    worker_prompt = (
        f"You run the commands your objective names with {BASH_STEP_KEY}, one after the other and exactly as written. When all of them "
        f"have finished, reply with exactly {code} and nothing else. You never run anything else."
    )
    run = _send(client, agent_id, message, dict.fromkeys(_BLOCKING_LETTERS, _BLOCKING_STEP_SECONDS), worker_prompt)
    try:
        ended = run.finish(client, _BLOCKING_DEADLINE_SECONDS)
        reply, everything = _stored(client, run.chat_id)
        starts = run.worker_start_times()
        return BlockingOutcome(
            ended=ended,
            delegations=len(run.delegation_times()),
            workers=len(starts),
            started=started_tags(run.log),
            finished=[step.tag for step in read_steps(run.log)],
            refusals=delegation_refusals_in(everything),
            reply=reply[:200],
            reply_has_worker_code=code in reply,
            delegation_seconds=run.ended_at[0] - starts[0] if starts else 0.0,
            alive=processes_with_marker(str(run.script)),
            events=run.events,
        )
    finally:
        run.kill_leftovers()


def test_a_blocking_delegation_of_a_worker_that_outlasts_the_executors_deadline_comes_back_with_the_workers_reply(
    client: TestClient,
) -> None:
    attempt = 0
    while True:
        attempt += 1
        outcome = _blocking_turn(client)
        print(f"E2E_DELEGATION_RECEIPTS_blocking: attempt={attempt} {outcome}", flush=True)
        check_e2e_errors(outcome.events)
        if outcome.conclusive or attempt == _BLOCKING_ATTEMPTS:
            break

    assert outcome.ended, f"the turn did not end within {_BLOCKING_DEADLINE_SECONDS}s: {outcome}"
    assert outcome.conclusive, f"the model did not make one delegation of one worker: {outcome}"
    assert outcome.refusals == [], f"the delegation was refused, stopped or cut: {outcome}"
    assert sorted(outcome.started) == sorted(_BLOCKING_LETTERS), f"the worker's shell steps did not each start once: {outcome}"
    assert sorted(outcome.finished) == sorted(_BLOCKING_LETTERS), (
        f"the worker's shell steps did not each run to their end: {outcome}"
    )
    assert outcome.reply_has_worker_code, f"the answer lacks the worker's reply: {outcome}"
    assert outcome.delegation_seconds > _EXECUTOR_DEADLINE_SECONDS, (
        f"the delegation ended in {outcome.delegation_seconds:.1f}s, inside the executor's {_EXECUTOR_DEADLINE_SECONDS:.0f}s deadline, "
        f"so nothing was checked: {outcome}"
    )
    assert outcome.alive == [], f"processes of the turn still alive after it ended: {outcome.alive}"


@dataclass(frozen=True)
class DetachedOutcome:
    """What a turn of four detached delegations, made one after another, left behind."""

    ended: bool
    delegations: int
    workers: int
    last_call_gap_seconds: float
    refusals: list[str]
    reply: str
    steps_finished: int
    alive: list[int]
    events: list[dict[str, object]] = field(repr=False)

    @property
    def conclusive(self) -> bool:
        """The fourth call came after the first three had their receipts: in a model response of its own."""
        return self.delegations == len(_DETACHED_LETTERS) and self.last_call_gap_seconds >= _ROUND_GAP_SECONDS


def _detached_turn(client: TestClient, agent_id: str) -> DetachedOutcome:
    calls = "\n".join(
        f"{number}. {_DELEGATE_TOOL}: mode single, agent_type {_WORKER_TYPE}, wait false, objective 'Run python3 {{script}} {letter}'"
        for number, letter in enumerate(_DETACHED_LETTERS, start=1)
    )
    message = (
        "Make these four calls one at a time, in this order: make a call only after the receipt of the call before it is back, and never "
        f"two calls in one response.\n{calls}\nWhen the fourth receipt is back, answer with the single word LAUNCHED."
    )
    worker_prompt = (
        f"You run the command your objective gives you, exactly as written, with {BASH_STEP_KEY}, then say that it finished. "
        "You never run anything else."
    )
    run = _send(client, agent_id, message, dict.fromkeys(_DETACHED_LETTERS, _DETACHED_STEP_SECONDS), worker_prompt)
    try:
        ended = run.finish(client, _DETACHED_DEADLINE_SECONDS)
        # The workers go on in the background once the turn is over: wait for them before reading their steps.
        holds_within(lambda: len(read_steps(run.log)) == len(_DETACHED_LETTERS), _WORKERS_END_SECONDS)
        reply, everything = _stored(client, run.chat_id)
        calls_made = run.delegation_times()
        return DetachedOutcome(
            ended=ended,
            delegations=len(calls_made),
            workers=len(run.worker_start_times()),
            last_call_gap_seconds=calls_made[-1] - calls_made[-2] if len(calls_made) >= 2 else 0.0,
            refusals=delegation_refusals_in(everything),
            reply=reply[:200],
            steps_finished=len(read_steps(run.log)),
            alive=processes_with_marker(str(run.script)),
            events=run.events,
        )
    finally:
        run.kill_leftovers()


def test_a_fourth_detached_delegation_after_three_receipts_is_not_stopped_as_a_run_of_failures(client: TestClient) -> None:
    agent_id = _agent(
        client,
        f"You hand chores to workers with {_DELEGATE_TOOL} and never run a command yourself. You do exactly what the user lists, in the "
        "order listed.",
    )
    inconclusive: list[DetachedOutcome] = []
    for attempt in range(1, _DETACHED_ATTEMPTS + 1):
        outcome = _detached_turn(client, agent_id)
        print(f"E2E_DELEGATION_RECEIPTS_detached: attempt={attempt} {outcome}", flush=True)
        check_e2e_errors(outcome.events)
        if outcome.conclusive:
            break
        inconclusive.append(outcome)
    else:
        pytest.fail(
            "no attempt made the fourth call after the first three had their receipts: "
            f"{[(o.delegations, o.last_call_gap_seconds, o.refusals) for o in inconclusive]}"
        )

    assert outcome.refusals == [], f"a delegation was refused, stopped or cut: {outcome}"
    assert outcome.ended, f"the turn did not end within {_DETACHED_DEADLINE_SECONDS}s: {outcome}"
    assert outcome.workers == len(_DETACHED_LETTERS), f"fewer than four workers were announced: {outcome}"
    assert "LAUNCHED" in outcome.reply, f"the turn did not end with the agent's answer: {outcome}"
    assert outcome.steps_finished == len(_DETACHED_LETTERS), (
        f"a worker's shell step did not finish after the turn ended: {outcome}"
    )
    assert outcome.alive == [], f"processes of the turn still alive after the workers ended: {outcome.alive}"
