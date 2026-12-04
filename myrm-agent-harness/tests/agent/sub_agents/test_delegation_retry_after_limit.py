"""A delegation the in-flight limit turned away is taken when the model sends it again; one that was taken is not taken twice.

The receipt of a turned-away delegation tells the model to retry, so the guard against repeating a delegation must not
count a turned-away one as made. The delegate tool, that guard, the manager's limit and its receipt are the shipped code
(``tests/support/delegation_stack.py``); only what a child does once it runs is scripted.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from langchain_core.tools import StructuredTool

from myrm_agent_harness.agent.sub_agents.budget_scaling import DEFAULT_MAX_CHILDREN_PER_AGENT
from tests.support.delegation_stack import DelegatingParent, delegation_tool, scripted_children
from tests.support.marked_processes import wait_until

LIMIT_PHRASE = "Active child limit exceeded"
REPEAT_PREVENTED = "repeat-prevented"
TAKEN_STATUS = "running"


@pytest.fixture
async def parent() -> AsyncIterator[DelegatingParent]:
    parent = DelegatingParent()
    yield parent
    await parent.settle()


async def _delegate(parent: DelegatingParent, objective: str) -> dict[str, object]:
    tool = delegation_tool(parent)
    assert isinstance(tool, StructuredTool) and tool.coroutine is not None
    receipt = await tool.coroutine(agent_type="explore", objective=objective, wait=False)
    assert isinstance(receipt, dict)
    return receipt


async def _fill_the_limit(parent: DelegatingParent) -> None:
    for index in range(DEFAULT_MAX_CHILDREN_PER_AGENT):
        receipt = await _delegate(parent, f"chore-{index}")
        assert receipt["status"] == TAKEN_STATUS, receipt


def _room(parent: DelegatingParent) -> int:
    return parent._subagent_manager.get_capacity_snapshot().remaining_slots


async def test_a_delegation_the_limit_turned_away_is_taken_when_it_is_sent_again(parent: DelegatingParent) -> None:
    with scripted_children(parent, seconds=0.3) as children:
        await _fill_the_limit(parent)
        turned_away = await _delegate(parent, "one-too-many")
        await wait_until(lambda: _room(parent) > 0)
        again = await _delegate(parent, "one-too-many")
        await wait_until(lambda: len(children.finished) == DEFAULT_MAX_CHILDREN_PER_AGENT + 1)

    assert turned_away["success"] is False
    assert LIMIT_PHRASE in str(turned_away["error"])
    assert again["status"] == TAKEN_STATUS, again


async def test_a_delegation_that_was_taken_is_not_taken_twice_whether_or_not_the_limit_turned_another_away(
    parent: DelegatingParent,
) -> None:
    with scripted_children(parent, seconds=0.3):
        await _fill_the_limit(parent)
        await _delegate(parent, "one-too-many")
        await wait_until(lambda: _room(parent) > 0)
        retried = await _delegate(parent, "one-too-many")
        taken_again = await _delegate(parent, "chore-0")
        retried_again = await _delegate(parent, "one-too-many")

    assert retried["status"] == TAKEN_STATUS, retried
    assert taken_again["task_id"] == REPEAT_PREVENTED
    assert retried_again["task_id"] == REPEAT_PREVENTED
