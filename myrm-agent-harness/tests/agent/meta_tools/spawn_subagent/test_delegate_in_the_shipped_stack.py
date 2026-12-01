"""Delegations the model starts, as the shipped agent runs them.

The model reaches ``delegate_task_tool`` through the middleware stack ``build_middlewares`` assembles: the tool
executor (a deadline of its own and one more run), the loop guard (which rates each answer and stops a run after three
failures in a row) and the rest. Each test compiles that graph around the real tool over a real ``SubagentManager``
whose children only work for a set time (``tests/support/delegation_stack.py``).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from tests.support.delegation_stack import DelegatingParent, delegate_turn, delegation_tool, scripted_children
from tests.support.shipped_graph import shipped_agent, shipped_session


@pytest.fixture(autouse=True)
def _session(tmp_path: Path) -> Iterator[None]:
    with shipped_session(tmp_path):
        yield


@pytest.fixture
async def parent() -> AsyncIterator[DelegatingParent]:
    parent = DelegatingParent()
    yield parent
    await parent.settle()


async def _run(parent: DelegatingParent, *turns: AIMessage) -> list[ToolMessage]:
    _, agent = shipped_agent([*turns, AIMessage(content="done")], [delegation_tool(parent)])
    result = await agent.ainvoke({"messages": [HumanMessage(content="go")]})
    return [m for m in result["messages"] if isinstance(m, ToolMessage)]


async def test_detached_delegations_in_a_row_are_not_rated_failures_for_the_budget_they_report(
    parent: DelegatingParent,
) -> None:
    """A detached delegation answers with the child's budget (``timeout_seconds``), which is no wording of a failure."""
    with scripted_children(parent, seconds=0.05):
        answers = await _run(parent, delegate_turn("one", "two", "three"), delegate_turn("four"))

    assert [m.status for m in answers] == ["success"] * 4
    assert all('"status": "running"' in str(m.content) or "'status': 'running'" in str(m.content) for m in answers)
