"""A tool-call limit LangChain's middleware enforced, as the events a person watching the run sees.

The blocked call's result comes from the real ``ToolCallLimitMiddleware``: the limit is recognised by the sentence
that result opens with, so a hand-written sentence could not notice the two drifting apart.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from langchain.agents.middleware import ToolCallLimitMiddleware
from langchain.agents.middleware.tool_call_limit import ToolCallLimitState
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from myrm_agent_harness.agent.streaming.event_handlers import _handle_tool_result
from myrm_agent_harness.agent.streaming.types import AgentEventType

_TOOL = "bash_code_execute_tool"


def _blocked_call_result(limited_tool: str | None) -> ToolMessage:
    """The result the middleware gives the second call of a run that may make one."""
    middleware = ToolCallLimitMiddleware(tool_name=limited_tool, run_limit=1, exit_behavior="continue")
    calls = [{"name": _TOOL, "args": {}, "id": f"call_{number}"} for number in (1, 2)]
    state: ToolCallLimitState[object] = {
        "messages": [HumanMessage(content="go"), AIMessage(content="", tool_calls=calls)],
        "run_tool_call_count": {},
        "thread_tool_call_count": {},
    }
    update = middleware.after_model(state, MagicMock())
    assert update is not None
    (blocked,) = update["messages"]
    assert isinstance(blocked, ToolMessage)
    return blocked


async def _events(msg: ToolMessage) -> list[dict[str, object]]:
    return [event async for event in _handle_tool_result(msg, "test_msg_id", None)]


@pytest.mark.asyncio
@pytest.mark.parametrize("limited_tool", [None, _TOOL], ids=["all_tools", "one_tool"])
async def test_handle_tool_result_engine_limit_tool_calls(limited_tool: str | None) -> None:
    """Both sentences the middleware uses emit ENGINE_LIMIT_REACHED after the error step."""
    events = await _events(_blocked_call_result(limited_tool))

    assert len(events) == 2

    assert events[0]["type"] == AgentEventType.TASKS_STEPS.value
    assert events[0]["status"] == "error"

    limit = events[1]
    assert limit["type"] == AgentEventType.ENGINE_LIMIT_REACHED.value
    data = limit["data"]
    assert isinstance(data, dict)
    assert data["limit_type"] == "max_tool_calls"
    assert data["tool_name"] == _TOOL
    # Engine budget limit is an agent-pipeline guard, not a tool/model failure.
    assert data["fault_side"] == "harness_pipeline"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        "E  assert 'Tool call limit exceeded' in output",
        "ToolExecutionError: Tool call limit exceeded. Do not call 'x' again.",
        "x" * 600 + "Tool call limit exceeded. Do not make additional tool calls.",
    ],
    ids=["quoted_in_an_assertion", "after_a_label", "after_a_long_error"],
)
async def test_a_failed_tool_that_quotes_the_limit_sentence_reports_no_limit(error: str) -> None:
    msg = ToolMessage(content=error, name=_TOOL, tool_call_id="call_1", status="error")

    events = await _events(msg)

    assert [event["type"] for event in events] == [AgentEventType.TASKS_STEPS.value]
