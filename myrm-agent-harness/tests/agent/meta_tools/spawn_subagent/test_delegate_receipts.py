"""What the model reads when a delegation is turned away, and what it may do about it.

The tool is the real ``delegate_task_tool`` over a real ``SubagentManager``; the receipt is classified by the sniffer the
tool executor applies to every tool answer (``tests/support/delegation_stack.py`` scripts only the children's work).
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from langchain_core.tools import BaseTool

from myrm_agent_harness.agent.middlewares.tooling.semantic_failure_sniffer import (
    SemanticFailureType,
    sniff_semantic_failure,
)
from myrm_agent_harness.agent.sub_agents.budget_scaling import DEFAULT_MAX_CHILDREN_PER_AGENT
from tests.support.delegation_stack import DelegatingParent, delegation_tool, scripted_children
from tests.support.marked_processes import wait_until


@pytest.fixture
async def parent() -> AsyncIterator[DelegatingParent]:
    parent = DelegatingParent()
    yield parent
    await parent.settle()


async def _delegate(tool: BaseTool, objective: str) -> dict[str, object]:
    answer = await tool.ainvoke({"mode": "single", "agent_type": "explore", "objective": objective, "wait": False})
    assert isinstance(answer, dict)
    return answer


def _tier(receipt: dict[str, object]) -> SemanticFailureType:
    return sniff_semantic_failure(receipt, tool_name="delegate_task_tool").failure_type


async def test_a_delegation_beyond_the_limit_is_refused_with_a_receipt_that_may_be_retried(
    parent: DelegatingParent,
) -> None:
    tool = delegation_tool(parent)
    with scripted_children(parent, seconds=30):
        accepted = [await _delegate(tool, f"chore {i}") for i in range(DEFAULT_MAX_CHILDREN_PER_AGENT)]
        refused = await _delegate(tool, "one chore too many")

    assert [receipt.get("status") for receipt in accepted] == ["running"] * DEFAULT_MAX_CHILDREN_PER_AGENT
    assert refused["success"] is False
    assert isinstance(refused["error"], str)
    assert "limit exceeded" in refused["error"]
    assert "SubAgentResult(" not in refused["error"]
    assert _tier(refused) is SemanticFailureType.RETRYABLE


async def test_a_refused_delegation_is_accepted_when_sent_again_once_a_child_has_ended(
    parent: DelegatingParent,
) -> None:
    manager = parent._subagent_manager
    tool = delegation_tool(parent)
    with scripted_children(parent, seconds=30):
        for i in range(DEFAULT_MAX_CHILDREN_PER_AGENT):
            await _delegate(tool, f"chore {i}")
        refused = await _delegate(tool, "one chore too many")
        manager.cancel_child(next(iter(manager.children)))
        await wait_until(lambda: manager.get_capacity_snapshot().remaining_slots > 0)
        again = await _delegate(tool, "one chore too many")

    assert refused["success"] is False
    assert again.get("status") == "running"


async def test_a_repeated_delegation_is_refused_as_one_to_change_not_to_send_again(parent: DelegatingParent) -> None:
    tool = delegation_tool(parent)
    with scripted_children(parent, seconds=0.05):
        await _delegate(tool, "the same chore")
        repeated = await _delegate(tool, "the same chore")

    assert repeated["success"] is False
    assert _tier(repeated) is SemanticFailureType.NON_RETRYABLE
