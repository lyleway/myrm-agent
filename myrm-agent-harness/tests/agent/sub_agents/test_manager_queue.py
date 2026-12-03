"""Children a manager holds beyond what it runs at once wait for a slot, the stream hears of a child when it holds one.

A child cancelled while it waits is ended there: it is never announced, never built and leaves nothing behind. The
queue, the wait clock, the cleanup and the start announcement around a child are the manager's own code; only what a
child does once it runs is scripted (``tests/support/delegation_stack.py``).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator

import pytest

from myrm_agent_harness.agent.streaming.types import AgentEventType
from myrm_agent_harness.agent.sub_agents import manager as manager_module
from myrm_agent_harness.agent.sub_agents.budget_scaling import DEFAULT_MAX_CHILDREN_PER_AGENT
from myrm_agent_harness.agent.sub_agents.types import (
    CancellationStrategy,
    SubagentConfig,
    SubAgentResult,
    SubAgentStatus,
)
from myrm_agent_harness.utils.runtime.cancellation import CancellationToken, CancelReason
from myrm_agent_harness.utils.runtime.progress_sink import set_tool_progress_sink
from tests.support.delegation_stack import DelegatingParent, scripted_children
from tests.support.marked_processes import wait_until

CONCURRENCY = manager_module._DEFAULT_CONCURRENCY
_SPAWN_LOGGER = "myrm_agent_harness.agent.sub_agents._manager_spawn"


class _Stream:
    """The chat stream a parent run is attached to: it records which children it was told have started."""

    def __init__(self) -> None:
        self.announced: list[str] = []

    async def emit(self, event: dict[str, object]) -> None:
        if event["type"] == AgentEventType.SUBAGENT_START.value:
            data = event["data"]
            assert isinstance(data, dict)
            self.announced.append(str(data["task_id"]))


class _ClosedStream:
    async def emit(self, event: dict[str, object]) -> None:
        raise RuntimeError("the stream is closed")


@pytest.fixture
async def parent() -> AsyncIterator[DelegatingParent]:
    parent = DelegatingParent()
    yield parent
    await parent.settle()


@pytest.fixture
async def stream() -> AsyncIterator[_Stream]:
    channel = _Stream()
    set_tool_progress_sink(channel)
    yield channel
    set_tool_progress_sink(None)


@pytest.fixture
async def closed_stream() -> AsyncIterator[None]:
    set_tool_progress_sink(_ClosedStream())
    yield
    set_tool_progress_sink(None)


async def _spawn(
    parent: DelegatingParent,
    name: str,
    *,
    wait: bool = False,
    config: SubagentConfig | None = None,
    internal: bool = False,
    cancel_token: CancellationToken | None = None,
) -> SubAgentResult | dict[str, object]:
    return await parent._subagent_manager.spawn_child(
        task_id=name,
        agent_type="explore",
        task_description=name,
        config=config or SubagentConfig(system_prompt="explore"),
        context={},
        tool_registry_getter=list,
        wait=wait,
        internal=internal,
        cancel_token=cancel_token,
    )


def _room(parent: DelegatingParent) -> int:
    return parent._subagent_manager.get_capacity_snapshot().remaining_slots


async def test_a_manager_limits_its_children_by_the_configured_default(parent: DelegatingParent) -> None:
    assert parent._subagent_manager.get_capacity_snapshot().max_children == DEFAULT_MAX_CHILDREN_PER_AGENT
    assert DEFAULT_MAX_CHILDREN_PER_AGENT > CONCURRENCY


async def test_children_beyond_the_concurrency_wait_for_a_slot_instead_of_being_refused(
    parent: DelegatingParent,
) -> None:
    with scripted_children(parent, seconds=0.1) as children:
        outcomes = [await _spawn(parent, f"child-{i}") for i in range(CONCURRENCY + 3)]
        assert all(isinstance(outcome, dict) for outcome in outcomes), "a child past the concurrency was refused"
        await wait_until(lambda: len(children.finished) == len(outcomes))

    assert children.peak == CONCURRENCY


async def test_a_child_beyond_the_limit_is_refused_until_room_frees(parent: DelegatingParent) -> None:
    with scripted_children(parent, seconds=0.3):
        accepted = [await _spawn(parent, f"child-{i}") for i in range(DEFAULT_MAX_CHILDREN_PER_AGENT)]
        refused = await _spawn(parent, "one-too-many")
        await wait_until(lambda: _room(parent) > 0)
        again = await _spawn(parent, "one-too-many")

    assert all(isinstance(outcome, dict) for outcome in accepted), "a child within the limit was refused"
    assert isinstance(refused, SubAgentResult)
    assert refused.payload is not None
    assert refused.payload["limit_type"] == "max_children_per_agent"
    assert isinstance(again, dict)


async def test_the_wait_for_a_blocking_child_starts_when_it_holds_a_slot(
    parent: DelegatingParent, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A timeout of 1 s is shorter than the child's queue time and run together (0.7 s + 0.7 s), longer than its run."""
    monkeypatch.setattr(SubagentConfig, "_MIN_TIMEOUT_SECONDS", 1)
    config = SubagentConfig(system_prompt="explore", timeout_seconds=1)
    with scripted_children(parent, seconds=0.7):
        for i in range(CONCURRENCY):
            await _spawn(parent, f"holder-{i}")
        outcome = await _spawn(parent, "queued", wait=True, config=config)

    assert isinstance(outcome, SubAgentResult)
    assert outcome.status is SubAgentStatus.COMPLETED


async def test_a_stop_ends_the_children_that_are_still_queued(parent: DelegatingParent, stream: _Stream) -> None:
    with scripted_children(parent, seconds=60) as children:
        for i in range(CONCURRENCY + 3):
            await _spawn(parent, f"child-{i}")
        await wait_until(lambda: children.running == CONCURRENCY)
        await parent.settle()

    assert children.finished == []
    assert children.running == 0
    assert sorted(children.stopped) == sorted(children.started)
    assert len(children.started) == CONCURRENCY, "a queued child took the slot of a child the stop had just ended"
    assert sorted(stream.announced) == sorted(children.started)


async def test_the_stream_hears_of_a_child_when_it_holds_a_slot_not_while_it_queues(
    parent: DelegatingParent, stream: _Stream
) -> None:
    """A queued child announced as started would show a clock and an overtime warning before it has done any work."""
    with scripted_children(parent, seconds=60) as children:
        for i in range(CONCURRENCY + 2):
            await _spawn(parent, f"child-{i}")
        await wait_until(lambda: children.running == CONCURRENCY)

        assert sorted(stream.announced) == sorted(children.started), "a queued child was announced as started"
        assert len(stream.announced) == CONCURRENCY

        parent._subagent_manager.cancel_child(children.started[0])
        await wait_until(lambda: len(children.started) == CONCURRENCY + 1)

        assert sorted(stream.announced) == sorted(children.started)
        assert len(set(stream.announced)) == len(stream.announced) == CONCURRENCY + 1, "a child was announced twice"
        await parent.settle()


@pytest.mark.parametrize(
    ("strategy", "graceful_timeout", "frees_slot"),
    [
        pytest.param(CancellationStrategy.GRACEFUL, 60.0, True, id="graceful-meets-a-free-slot"),
        pytest.param(CancellationStrategy.GRACEFUL, 0.2, False, id="graceful-forced-by-its-timeout"),
        pytest.param(CancellationStrategy.IMMEDIATE, 5.0, False, id="immediate"),
    ],
)
async def test_a_child_cancelled_while_it_queues_never_starts_however_its_cancel_ends_it(
    parent: DelegatingParent,
    stream: _Stream,
    strategy: CancellationStrategy,
    graceful_timeout: float,
    frees_slot: bool,
) -> None:
    config = SubagentConfig(
        system_prompt="explore", cancellation_strategy=strategy, graceful_cancel_timeout_seconds=graceful_timeout
    )
    manager = parent._subagent_manager
    with scripted_children(parent, seconds=60) as children:
        for i in range(CONCURRENCY):
            await _spawn(parent, f"holder-{i}")
        await _spawn(parent, "queued", config=config)
        await wait_until(lambda: children.running == CONCURRENCY)

        assert manager.cancel_child("queued")
        if frees_slot:
            assert manager.cancel_child("holder-0"), "the holder that should free a slot could not be cancelled"
        await wait_until(lambda: "queued" not in manager.children)

        assert "queued" not in stream.announced
        assert "queued" not in children.started
        assert manager.child_results["queued"].status is SubAgentStatus.CANCELLED
        assert "queued" not in manager._cancel_flags, "the cancel flag of a child that never ran stays behind"
        await parent.settle()


async def test_a_child_cancelled_before_its_task_first_runs_leaves_no_cancel_flag(parent: DelegatingParent) -> None:
    config = SubagentConfig(system_prompt="explore", cancellation_strategy=CancellationStrategy.IMMEDIATE)
    manager = parent._subagent_manager
    with scripted_children(parent, seconds=60) as children:
        await _spawn(parent, "child", config=config)
        # Nothing was awaited since the spawn: the child's task has not taken a step, so its coroutine never runs.
        assert manager.cancel_child("child")
        await wait_until(lambda: "child" not in manager.children)

    assert children.started == []
    assert "child" not in manager._cancel_flags


async def test_a_stop_through_the_request_token_starts_none_of_the_queued_children(
    parent: DelegatingParent, stream: _Stream
) -> None:
    token = CancellationToken()
    with scripted_children(parent, seconds=60) as children:
        for i in range(CONCURRENCY + 3):
            await _spawn(parent, f"child-{i}", cancel_token=token)
        await wait_until(lambda: children.running == CONCURRENCY)

        token.cancel(CancelReason.USER_CANCELLED)
        await wait_until(lambda: not parent._subagent_manager.children)

    assert len(children.started) == CONCURRENCY, "a queued child took the slot of a child the stop had just ended"
    assert sorted(stream.announced) == sorted(children.started)
    assert {result.status for result in parent._subagent_manager.child_results.values()} == {SubAgentStatus.CANCELLED}


async def test_a_blocking_delegation_cancelled_while_it_queues_is_answered_cancelled_without_starting(
    parent: DelegatingParent,
) -> None:
    manager = parent._subagent_manager
    with scripted_children(parent, seconds=60) as children:
        for i in range(CONCURRENCY):
            await _spawn(parent, f"holder-{i}")
        await wait_until(lambda: children.running == CONCURRENCY)
        blocked = asyncio.create_task(_spawn(parent, "queued", wait=True))
        await wait_until(lambda: "queued" in manager.children)

        manager.cancel_all(include_detached=True)
        outcome = await blocked

    assert isinstance(outcome, SubAgentResult)
    assert outcome.status is SubAgentStatus.CANCELLED
    assert "queued" not in children.started


async def test_an_internal_child_is_never_announced(parent: DelegatingParent, stream: _Stream) -> None:
    with scripted_children(parent, seconds=60) as children:
        await _spawn(parent, "internal-child", internal=True)
        await wait_until(lambda: children.running == 1)

        assert stream.announced == []
        await parent.settle()


@pytest.mark.usefixtures("closed_stream")
async def test_a_stream_that_cannot_be_told_never_stops_the_child(
    parent: DelegatingParent, caplog: pytest.LogCaptureFixture
) -> None:
    with scripted_children(parent, seconds=60) as children, caplog.at_level(logging.WARNING, logger=_SPAWN_LOGGER):
        await _spawn(parent, "child")
        await wait_until(lambda: children.running == 1)
        await parent.settle()

    warnings = [record for record in caplog.records if record.name == _SPAWN_LOGGER]
    assert len(warnings) == 1
    assert "child" in warnings[0].getMessage()


async def test_a_manager_without_children_has_none_running(parent: DelegatingParent) -> None:
    assert not parent.has_running_children()


async def test_a_manager_has_running_children_while_one_runs_or_waits_for_a_slot_and_none_once_they_ended(
    parent: DelegatingParent,
) -> None:
    with scripted_children(parent, seconds=60) as children:
        for i in range(CONCURRENCY + 2):
            await _spawn(parent, f"child-{i}")
        await wait_until(lambda: children.running == CONCURRENCY)

        assert parent.has_running_children()

        await parent.settle()

    assert not parent.has_running_children()


async def test_a_detached_child_still_runs_when_the_run_that_started_it_ends_normally(parent: DelegatingParent) -> None:
    """A run that ends normally cancels the children it waits for only: the detached ones, and the step each is in, go on."""
    with scripted_children(parent, seconds=60) as children:
        await _spawn(parent, "detached", wait=False)
        await wait_until(lambda: children.running == 1)

        parent.cancel_all_children(include_detached=False)

        assert parent.has_running_children()
        assert children.stopped == []


async def test_a_child_that_ignores_a_cancel_still_counts_until_its_task_has_ended(parent: DelegatingParent) -> None:
    """The list reports a child whose cancel was requested as cancelled; the manager's own count is of tasks not done."""
    config = SubagentConfig(
        system_prompt="explore",
        cancellation_strategy=CancellationStrategy.GRACEFUL,
        graceful_cancel_timeout_seconds=60.0,
    )
    with scripted_children(parent, seconds=60, heeds_stop=False) as children:
        await _spawn(parent, "stubborn", config=config)
        await wait_until(lambda: children.running == 1)

        assert parent.cancel_child("stubborn")

        assert [child["status"] for child in parent.list_children()] == [SubAgentStatus.CANCELLED.value]
        assert parent.has_running_children()


async def test_an_internal_child_counts_though_the_list_does_not_show_it(parent: DelegatingParent) -> None:
    with scripted_children(parent, seconds=60) as children:
        await _spawn(parent, "internal-child", internal=True)
        await wait_until(lambda: children.running == 1)

        assert parent.list_children() == []
        assert parent.has_running_children()
