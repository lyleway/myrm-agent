"""A tool's failures are counted from call to call on the graph a run builds, and every reader of the run sees them.

The shipped middleware stack is compiled into a real graph over a scripted model. A tool call and a model call run in
copies of the context the run opened its counters in, and a value bound in a copy is lost when the call ends, so each
test reads the counters from inside such a call, the way the replan limit, the advisor router and the stream do.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import NoReturn
from unittest.mock import MagicMock

import pytest
from langchain.agents.middleware import AgentMiddleware, AgentState
from langchain.agents.middleware.types import ModelRequest, ModelResponse, ToolCallRequest
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import BaseTool, tool

from myrm_agent_harness.agent._internals._agent_helpers import child_run_scope
from myrm_agent_harness.agent.middlewares._session_context import set_approval_session
from myrm_agent_harness.agent.middlewares.advisor_risk_trigger_router import (
    AdvisorRiskTriggerRouter,
    RiskTriggerReason,
)
from myrm_agent_harness.agent.middlewares.replan_middleware import (
    ReplanMiddleware,
    get_max_consecutive_replan_errors,
    get_replan_error_summary,
    reset_replan_attempts,
)
from myrm_agent_harness.agent.types import EngineParams
from tests.support.shipped_graph import shipped_agent, shipped_session

FLAKY = "flaky"
BROKEN = "broken"


@dataclass
class Seen:
    """What the counters of a run held at each tool call and at each model call, and what the router made of them."""

    in_tools: list[dict[str, int]] = field(default_factory=list)
    in_model: list[dict[str, int]] = field(default_factory=list)
    risks: list[RiskTriggerReason | None] = field(default_factory=list)


class ModelCallProbe(AgentMiddleware[AgentState[object], None, object]):
    """Reads the counters in every model call, as the advisor router does before the acting model answers."""

    def __init__(self, seen: Seen) -> None:
        super().__init__()
        self._seen = seen
        self._router = AdvisorRiskTriggerRouter()

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelResponse]],
    ) -> ModelResponse:
        self._seen.in_model.append(get_replan_error_summary())
        decision = self._router.evaluate_trigger(None, current_turn=len(self._seen.risks) * 10)
        self._seen.risks.append(decision.reason)
        return await handler(request)


def _failing_tool(seen: Seen, name: str) -> BaseTool:
    @tool(name)
    async def failing(reason: str) -> str:
        """Fail with *reason*, or succeed when it is ``ok``."""
        seen.in_tools.append(get_replan_error_summary())
        await asyncio.sleep(0)
        if reason == "ok":
            return "fine"
        raise RuntimeError(reason)

    return failing


def _call(number: int, tool_name: str, reason: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"id": f"call_{number}", "name": tool_name, "args": {"reason": reason}}])


async def _run(
    seen: Seen,
    script: list[AIMessage],
    *tool_names: str,
    engine: EngineParams | None = None,
    session: str = "",
    extra_tools: Sequence[BaseTool] = (),
) -> None:
    """One run as ``run_agent_loop`` starts it: its session is set and its counters are opened, in the context the graph
    streams in. Runs of different sessions keep their loop guards apart, as the runs of two chats do."""
    set_approval_session(session)
    reset_replan_attempts()
    tools = [*(_failing_tool(seen, name) for name in tool_names), *extra_tools]
    _, agent = shipped_agent(script, tools, engine=engine, ahead=[ModelCallProbe(seen)])
    await agent.ainvoke({"messages": [HumanMessage(content="go")]}, {"recursion_limit": 200})


@pytest.fixture(autouse=True)
def _clean_session(tmp_path: Path) -> Iterator[None]:
    with shipped_session(tmp_path):
        yield


async def test_a_tool_that_keeps_failing_sees_the_failures_before_it_from_call_to_call() -> None:
    seen = Seen()
    script = [
        _call(1, FLAKY, "boom 1"),
        _call(2, FLAKY, "boom 2"),
        _call(3, FLAKY, "boom 3"),
        AIMessage(content="done"),
    ]

    await _run(seen, script, FLAKY)

    assert seen.in_tools == [{}, {FLAKY: 1}, {FLAKY: 2}]
    assert get_replan_error_summary() == {FLAKY: 3}
    assert get_max_consecutive_replan_errors() == 3


async def test_only_the_success_of_the_tool_itself_starts_its_count_again() -> None:
    seen = Seen()
    script = [
        _call(1, FLAKY, "boom 1"),
        _call(2, BROKEN, "ok"),
        _call(3, FLAKY, "boom 3"),
        _call(4, FLAKY, "ok"),
        _call(5, FLAKY, "boom 5"),
        AIMessage(content="done"),
    ]

    await _run(seen, script, FLAKY, BROKEN)

    assert seen.in_tools == [{}, {FLAKY: 1}, {FLAKY: 1}, {FLAKY: 2}, {}]
    assert get_replan_error_summary() == {FLAKY: 1}


async def test_the_model_call_after_a_failure_reads_the_count_the_failure_left() -> None:
    seen = Seen()
    script = [_call(1, FLAKY, "boom 1"), _call(2, FLAKY, "boom 2"), AIMessage(content="done")]

    await _run(seen, script, FLAKY)

    assert seen.in_model == [{}, {FLAKY: 1}, {FLAKY: 2}]


async def test_the_advisor_router_triggers_on_a_tool_that_failed_twice_in_a_row() -> None:
    seen = Seen()
    script = [_call(1, FLAKY, "boom 1"), _call(2, FLAKY, "boom 2"), AIMessage(content="done")]

    await _run(seen, script, FLAKY)

    assert seen.risks == [None, None, RiskTriggerReason.CONSECUTIVE_TOOL_FAILURES]


async def test_the_advisor_router_triggers_on_two_tools_that_each_failed_once() -> None:
    seen = Seen()
    script = [_call(1, FLAKY, "boom 1"), _call(2, BROKEN, "boom 2"), AIMessage(content="done")]

    await _run(seen, script, FLAKY, BROKEN)

    assert seen.risks == [None, None, RiskTriggerReason.MULTI_TOOL_FAILURES]


async def test_two_runs_at_the_same_time_count_only_their_own_failures() -> None:
    first, second = Seen(), Seen()

    def failing_three_times(name: str) -> list[AIMessage]:
        return [_call(number, name, f"boom {number}") for number in (1, 2, 3)] + [AIMessage(content="done")]

    await asyncio.gather(
        _run(first, failing_three_times("flaky_a"), "flaky_a", session="chat-a"),
        _run(second, failing_three_times("flaky_b"), "flaky_b", session="chat-b"),
    )

    assert first.in_tools == [{}, {"flaky_a": 1}, {"flaky_a": 2}]
    assert second.in_tools == [{}, {"flaky_b": 1}, {"flaky_b": 2}]


async def _fail_twice(tool_name: str) -> None:
    """Two failures of *tool_name* through a ``ReplanMiddleware``, as the graph's tool node would hand them to it."""
    middleware = ReplanMiddleware()
    request = ToolCallRequest(
        tool_call={"name": tool_name, "args": {}, "id": "call_1"}, tool=MagicMock(), state={}, runtime=MagicMock()
    )

    async def failing(_: ToolCallRequest) -> NoReturn:
        raise RuntimeError("boom")

    await middleware.awrap_tool_call(request, failing)
    await middleware.awrap_tool_call(request, failing)


async def test_a_nested_run_counts_its_failures_apart_from_the_run_that_delegated_to_it() -> None:
    """A child runs inline in its parent's delegating tool call and opens counters of its own there."""
    seen = Seen()
    child_counts: list[dict[str, int]] = []

    @tool("delegate")
    async def delegate() -> str:
        """Run a nested run inside this tool call."""
        with child_run_scope("task-1"):
            reset_replan_attempts()
            await _fail_twice("inner")
            child_counts.append(get_replan_error_summary())
        return "child done"

    script = [
        _call(1, FLAKY, "boom 1"),
        AIMessage(content="", tool_calls=[{"id": "delegate_1", "name": "delegate", "args": {}}]),
        _call(2, FLAKY, "boom 2"),
        AIMessage(content="done"),
    ]

    await _run(seen, script, FLAKY, extra_tools=[delegate])

    assert child_counts == [{"inner": 2}]
    assert seen.in_tools == [{}, {FLAKY: 1}]
    assert get_replan_error_summary() == {FLAKY: 2}


async def test_a_context_no_run_opened_counters_in_still_counts_the_failures_it_sees() -> None:
    await _fail_twice(FLAKY)

    assert get_replan_error_summary() == {FLAKY: 2}
