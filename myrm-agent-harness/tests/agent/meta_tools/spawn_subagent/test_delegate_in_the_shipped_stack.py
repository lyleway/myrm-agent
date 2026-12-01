"""Delegations the model starts, as the shipped agent runs them.

The model reaches ``delegate_task_tool`` through the middleware stack ``build_middlewares`` assembles: the tool executor
(a deadline of its own and one more run), the loop guard (which rates each answer and stops a run after three failures
in a row) and the rest. A child keeps the clock of its own configuration (``SubagentConfig.timeout_seconds``), so a
deadline of the executor would cut work that is in order and run it again as a second child, which the delegation
refuses as a repeat. Each test compiles that graph around the real tool over a real ``SubagentManager`` whose children
only work for a set time (``tests/support/delegation_stack.py``); the tests about the executor's deadline shrink it, so
that they do not wait a minute for it. The only limits on a turn of many delegations are the manager's (children in
flight, children that run at once).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from myrm_agent_harness.agent.middlewares.tooling import tool_executor
from myrm_agent_harness.agent.sub_agents import manager as manager_module
from myrm_agent_harness.agent.sub_agents.types import SubagentConfig, SubAgentStatus
from myrm_agent_harness.utils.runtime.cancellation import CancellationToken, OperationCancelledError, set_cancel_token
from tests.support.delegation_stack import (
    DelegatingParent,
    ScriptedChildren,
    batch_turn,
    delegate_turn,
    delegation_tool,
    scripted_children,
)
from tests.support.marked_processes import wait_until
from tests.support.shipped_graph import shipped_agent, shipped_session

CONCURRENCY = manager_module._DEFAULT_CONCURRENCY
EXECUTOR_DEADLINE_S = 0.3
STOP_GRACE_S = 0.5
CHILD_SECONDS = 1.0


@pytest.fixture(autouse=True)
def _session(tmp_path: Path) -> Iterator[None]:
    with shipped_session(tmp_path):
        yield


@pytest.fixture
def short_executor_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """The deadline the executor gives a tool and the grace period it gives a stopped call, shrunk."""
    monkeypatch.setattr(tool_executor, "get_tool_timeout", lambda name, args: EXECUTOR_DEADLINE_S)
    monkeypatch.setattr(tool_executor, "_STOP_GRACE_S", STOP_GRACE_S)


@pytest.fixture
async def parent() -> AsyncIterator[DelegatingParent]:
    parent = DelegatingParent()
    yield parent
    await parent.settle()


async def _run(parent: DelegatingParent, *turns: AIMessage, timeout_seconds: int | None = None) -> list[ToolMessage]:
    _, agent = shipped_agent(
        [*turns, AIMessage(content="done")], [delegation_tool(parent, timeout_seconds=timeout_seconds)]
    )
    result = await agent.ainvoke({"messages": [HumanMessage(content="go")]})
    return [m for m in result["messages"] if isinstance(m, ToolMessage)]


async def test_detached_delegations_in_a_row_are_not_rated_failures_for_the_budget_they_report(
    parent: DelegatingParent,
) -> None:
    """A detached delegation answers with the child's budget (``timeout_seconds``), which is no wording of a failure."""
    with scripted_children(parent, seconds=0.05):
        answers = await _run(parent, delegate_turn("one", "two", "three"), delegate_turn("four"))

    assert [m.status for m in answers] == ["success"] * 4
    assert all("running" in str(m.content) for m in answers)


async def test_a_model_turn_may_delegate_more_than_runs_at_once_and_the_rest_wait_for_a_slot(
    parent: DelegatingParent,
) -> None:
    """No delegation is cut off the model's turn: with the concurrency full, the later ones queue in the manager."""
    objectives = [f"chore-{i}" for i in range(CONCURRENCY + 3)]
    with scripted_children(parent, seconds=0.1) as children:
        answers = await _run(parent, delegate_turn(*objectives), delegate_turn("after"))
        assert len(answers) == len(objectives) + 1, "delegations of the model's turn were cut"
        await wait_until(lambda: len(children.finished) == len(answers))

    assert [m.status for m in answers] == ["success"] * len(answers)
    assert all("running" in str(m.content) for m in answers)
    assert children.peak == CONCURRENCY


@pytest.mark.usefixtures("short_executor_clock")
async def test_a_blocking_delegation_longer_than_the_executors_deadline_completes_in_one_run(
    parent: DelegatingParent,
) -> None:
    with scripted_children(parent, seconds=CHILD_SECONDS) as children:
        answers = await _run(parent, delegate_turn("slow", wait=True))

    assert [m.status for m in answers] == ["success"]
    assert SubAgentStatus.COMPLETED.value in str(answers[0].content)
    assert (len(children.started), len(children.finished)) == (1, 1)


@pytest.mark.usefixtures("short_executor_clock")
async def test_a_batch_whose_children_outlast_the_executors_deadline_completes_in_one_run(
    parent: DelegatingParent,
) -> None:
    with scripted_children(parent, seconds=CHILD_SECONDS) as children:
        answers = await _run(parent, batch_turn("first", "second", wait=True))

    assert [m.status for m in answers] == ["success"]
    assert str(answers[0].content).count(SubAgentStatus.COMPLETED.value) >= 2
    assert (len(children.started), len(children.finished)) == (2, 2)


@pytest.mark.usefixtures("short_executor_clock")
async def test_the_clock_of_the_child_ends_the_wait_not_the_deadline_of_the_executor(
    parent: DelegatingParent, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The child's own timeout (1 s here) is longer than the executor's deadline (0.3 s) and ends the wait."""
    monkeypatch.setattr(SubagentConfig, "_MIN_TIMEOUT_SECONDS", 1)
    with scripted_children(parent, seconds=30) as children:
        answers = await _run(parent, delegate_turn("endless", wait=True), timeout_seconds=1)

    assert len(answers) == 1
    assert SubAgentStatus.TIMED_OUT.value in str(answers[0].content)
    assert "still running in background" in str(answers[0].content)
    assert (len(children.started), len(children.finished), children.running) == (1, 0, 1)


async def _stop_when_started(token: CancellationToken, children: ScriptedChildren) -> float:
    """Stop the request once a child runs; the time of the stop."""
    while not children.started:
        await asyncio.sleep(0.01)
    token.cancel()
    return time.monotonic()


@pytest.mark.usefixtures("short_executor_clock")
@pytest.mark.parametrize("heeds_stop", [True, False], ids=["child_ends_at_the_stop", "child_never_looks_at_it"])
async def test_a_stop_ends_a_blocking_delegation_whatever_the_child_does(
    parent: DelegatingParent, heeds_stop: bool
) -> None:
    """The delegation has no deadline of the executor's, so the stop and its grace period are what end it."""
    token = CancellationToken("delegation-stop")
    set_cancel_token(token)
    try:
        with scripted_children(parent, seconds=60, heeds_stop=heeds_stop) as children:
            stopper = asyncio.create_task(_stop_when_started(token, children))
            # After the delegation ends, the run's next model call refuses to start on the stopped request.
            with pytest.raises(OperationCancelledError):
                await _run(parent, delegate_turn("endless", wait=True))
            ended = time.monotonic()
            stopped_at = await stopper
    finally:
        set_cancel_token(None)

    assert ended - stopped_at < STOP_GRACE_S + 5
    assert len(children.started) == 1
    if heeds_stop:
        assert children.stopped == children.started
