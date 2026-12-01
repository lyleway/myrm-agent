"""Children a manager holds beyond what it runs at once wait for a slot, and its limit is the configured one.

The queue, the wait clock and the cleanup around a child are the manager's own code; only what a child does once it
runs is scripted (``tests/support/delegation_stack.py``).
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from myrm_agent_harness.agent.sub_agents import manager as manager_module
from myrm_agent_harness.agent.sub_agents.budget_scaling import DEFAULT_MAX_CHILDREN_PER_AGENT
from myrm_agent_harness.agent.sub_agents.types import SubagentConfig, SubAgentResult, SubAgentStatus
from tests.support.delegation_stack import DelegatingParent, scripted_children
from tests.support.marked_processes import wait_until

CONCURRENCY = manager_module._DEFAULT_CONCURRENCY


@pytest.fixture
async def parent() -> AsyncIterator[DelegatingParent]:
    parent = DelegatingParent()
    yield parent
    await parent.settle()


async def _spawn(
    parent: DelegatingParent, name: str, *, wait: bool = False, config: SubagentConfig | None = None
) -> SubAgentResult | dict[str, object]:
    return await parent._subagent_manager.spawn_child(
        task_id=name,
        agent_type="explore",
        task_description=name,
        config=config or SubagentConfig(system_prompt="explore"),
        context={},
        tool_registry_getter=list,
        wait=wait,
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


async def test_a_stop_ends_the_children_that_are_still_queued(parent: DelegatingParent) -> None:
    with scripted_children(parent, seconds=60) as children:
        for i in range(CONCURRENCY + 3):
            await _spawn(parent, f"child-{i}")
        await wait_until(lambda: children.running == CONCURRENCY)
        await parent.settle()

    assert children.finished == []
    assert children.running == 0
    assert sorted(children.stopped) == sorted(children.started)
