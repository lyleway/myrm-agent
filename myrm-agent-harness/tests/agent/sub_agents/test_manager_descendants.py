"""A child that ended while its own detached children still run keeps its parent's manager busy, and a stop reaches them.

A run that ends normally leaves the ``wait=false`` children of its children running. Those grandchildren sit in the
ended child's own manager, which nothing but this manager's reference to that child reaches; the host that asks whether
anything still runs for an agent (before it closes the shell they all share) asks the manager of the agent it holds.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import cast
from unittest.mock import MagicMock, patch

import pytest

from myrm_agent_harness.agent.base_agent import BaseAgent
from myrm_agent_harness.agent.streaming.types import AgentEventType
from myrm_agent_harness.agent.sub_agents.types import (
    CancellationStrategy,
    SubagentConfig,
    SubAgentResult,
    SubAgentStatus,
)
from tests.support.delegation_stack import DelegatingParent, scripted_children
from tests.support.marked_processes import wait_until

_Run = Callable[..., Awaitable[SubAgentResult]]


@pytest.fixture
async def parent() -> AsyncIterator[DelegatingParent]:
    parent = DelegatingParent()
    yield parent
    await parent.settle()


@pytest.fixture
async def lead() -> AsyncIterator[DelegatingParent]:
    """The agent a child runs as: its own manager over its own children."""
    lead = DelegatingParent()
    yield lead
    await lead.settle()


async def _spawn(
    parent: DelegatingParent, name: str, strategy: CancellationStrategy = CancellationStrategy.GRACEFUL
) -> None:
    await parent._subagent_manager.spawn_child(
        task_id=name,
        agent_type="explore",
        task_description=name,
        config=SubagentConfig(system_prompt="explore", cancellation_strategy=strategy),
        context={},
        tool_registry_getter=list,
        wait=False,
    )


def _detaches_then_ends(lead: DelegatingParent, grandchild: str) -> _Run:
    """A child's run: it starts one detached child of its own and answers at once."""

    async def run(
        *, task_id: str, agent_type: str, children_agents: dict[str, BaseAgent], **_: object
    ) -> SubAgentResult:
        children_agents[task_id] = cast("BaseAgent", lead)  # where the executor keeps the agent it built for a child
        await _spawn(lead, grandchild)
        return SubAgentResult(
            success=True,
            task_id=task_id,
            agent_type=agent_type,
            result="done",
            completed_at=time.time(),
            status=SubAgentStatus.COMPLETED,
        )

    return run


async def test_a_child_that_ended_keeps_the_manager_busy_while_its_detached_child_runs(
    parent: DelegatingParent, lead: DelegatingParent
) -> None:
    with (
        scripted_children(lead, seconds=60) as grandchildren,
        patch.object(parent._subagent_manager._executor, "run_with_retry", _detaches_then_ends(lead, "grandchild")),
    ):
        await _spawn(parent, "lead")
        await wait_until(lambda: grandchildren.running == 1 and "lead" not in parent._subagent_manager.children)

        assert parent.has_running_children()


async def test_the_agent_the_executor_built_for_a_child_is_the_one_kept_while_its_detached_child_runs(
    parent: DelegatingParent, lead: DelegatingParent
) -> None:
    """Through the real executor and the real finish of a run: nothing here registers the child's agent by hand."""
    agent = MagicMock()
    agent.last_run_stats.token_usage.total_tokens = 0
    agent.has_running_children = lead.has_running_children
    agent.cancel_all_children = lead.cancel_all_children

    async def run(*_: object, **__: object) -> AsyncIterator[dict[str, object]]:
        await _spawn(lead, "grandchild")
        yield {"type": AgentEventType.MESSAGE.value, "data": "done"}

    agent.run = run
    with (
        scripted_children(lead, seconds=60) as grandchildren,
        patch("myrm_agent_harness.agent.sub_agents.executor_attempt_mixin.build_child_agent", return_value=agent),
    ):
        await _spawn(parent, "lead")
        await wait_until(lambda: grandchildren.running == 1 and "lead" not in parent._subagent_manager.children)

        assert parent.has_running_children()


async def test_a_stop_reaches_the_detached_children_of_a_child_that_ended(
    parent: DelegatingParent, lead: DelegatingParent
) -> None:
    with (
        scripted_children(lead, seconds=60) as grandchildren,
        patch.object(parent._subagent_manager._executor, "run_with_retry", _detaches_then_ends(lead, "grandchild")),
    ):
        await _spawn(parent, "lead")
        await wait_until(lambda: grandchildren.running == 1 and "lead" not in parent._subagent_manager.children)

        assert parent.cancel_all_children() == 1

        await wait_until(lambda: grandchildren.stopped == ["grandchild"])
        await wait_until(lambda: not parent.has_running_children())


async def test_a_run_that_ends_normally_leaves_the_detached_children_of_an_ended_child_running(
    parent: DelegatingParent, lead: DelegatingParent
) -> None:
    with (
        scripted_children(lead, seconds=60) as grandchildren,
        patch.object(parent._subagent_manager._executor, "run_with_retry", _detaches_then_ends(lead, "grandchild")),
    ):
        await _spawn(parent, "lead")
        await wait_until(lambda: grandchildren.running == 1 and "lead" not in parent._subagent_manager.children)

        assert parent.cancel_all_children(include_detached=False) == 0

        assert grandchildren.stopped == []
        assert parent.has_running_children()


async def test_the_manager_is_idle_once_the_detached_children_of_an_ended_child_have_ended(
    parent: DelegatingParent, lead: DelegatingParent
) -> None:
    with (
        scripted_children(lead, seconds=0.2) as grandchildren,
        patch.object(parent._subagent_manager._executor, "run_with_retry", _detaches_then_ends(lead, "grandchild")),
    ):
        await _spawn(parent, "lead")
        await wait_until(lambda: grandchildren.running == 1)
        assert parent.has_running_children()

        await wait_until(lambda: grandchildren.finished == ["grandchild"])
        await wait_until(lambda: not parent.has_running_children())

        assert not parent._subagent_manager._lingering_agents


async def test_a_child_that_is_cancelled_takes_its_detached_children_with_it(
    parent: DelegatingParent, lead: DelegatingParent
) -> None:
    async def detaches_then_waits(
        *, task_id: str, agent_type: str, children_agents: dict[str, BaseAgent], **_: object
    ) -> SubAgentResult:
        children_agents[task_id] = cast("BaseAgent", lead)
        await _spawn(lead, "grandchild")
        await asyncio.sleep(60)
        raise AssertionError("the child was not cancelled")

    with (
        scripted_children(lead, seconds=60) as grandchildren,
        patch.object(parent._subagent_manager._executor, "run_with_retry", detaches_then_waits),
    ):
        await _spawn(parent, "lead", CancellationStrategy.IMMEDIATE)
        await wait_until(lambda: grandchildren.running == 1)

        parent.cancel_all_children()

        await wait_until(lambda: grandchildren.stopped == ["grandchild"])
        await wait_until(lambda: not parent.has_running_children())
        assert not parent._subagent_manager._lingering_agents
