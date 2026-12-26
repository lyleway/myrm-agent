"""Tests for IterationClosingMiddleware proactive closing, defiant tool interception, and cache safety (R1, G1, G2)."""

from __future__ import annotations

from collections.abc import Sequence
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import StructuredTool
from pydantic import Field

from myrm_agent_harness.agent._internals._agent_build import build_middlewares, create_registry
from myrm_agent_harness.agent._internals._agent_helpers import graph_recursion_limit
from myrm_agent_harness.agent.middlewares._session_context import set_goal_provider
from myrm_agent_harness.agent.middlewares.iteration_closing_middleware import (
    IterationClosingMiddleware,
    get_iteration_closing_state,
    is_iteration_closing_active,
    reset_iteration_closing_state,
)
from myrm_agent_harness.agent.streaming.event_handlers import process_messages_chunk
from myrm_agent_harness.agent.types import AgentRunStatistics


class _ScriptedToolModel(BaseChatModel):
    """Fake model recording every bound tool_choice/tools/messages and returning scripted replies."""

    replies: list[AIMessage]
    bound_calls: list[dict[str, object]] = Field(default_factory=list)
    seen_messages: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted-tool-model"

    def bind_tools(self, tools: Sequence[object], **kwargs: object) -> _ScriptedToolModel:
        self.bound_calls.append({"tool_count": len(tools), **kwargs})
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: object = None,
        **kwargs: object,
    ) -> ChatResult:
        _ = (stop, run_manager, kwargs)
        self.seen_messages.append(list(messages))
        idx = min(len(self.seen_messages) - 1, len(self.replies) - 1)
        return ChatResult(generations=[ChatGeneration(message=self.replies[idx])])


def _make_work_tool(counter: list[int]) -> StructuredTool:
    async def work() -> str:
        counter[0] += 1
        return f"step-{counter[0]}"

    return StructuredTool.from_function(coroutine=work, name="work", description="Run one work step.")


@pytest.mark.asyncio
async def test_proactive_closing_finishes_without_graph_recursion_error() -> None:
    """R1 (a), G1: model calling tools every round gets a toolless closing round and never hits GraphRecursionError."""
    executed = [0]
    tool = _make_work_tool(executed)
    model = _ScriptedToolModel(
        replies=[
            AIMessage(content="", tool_calls=[{"name": "work", "args": {}, "id": "c1"}]),
            AIMessage(content="", tool_calls=[{"name": "work", "args": {}, "id": "c2"}]),
            AIMessage(content="Verified findings: step-1 and step-2 completed."),
        ],
        bound_calls=[],
        seen_messages=[],
    )
    reset_iteration_closing_state(round_budget=2)
    graph = create_agent(
        model,
        [tool],
        system_prompt="System invariant prompt.",
        middleware=[IterationClosingMiddleware()],
    )

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="Summarize results")]},
        {"recursion_limit": graph_recursion_limit(2, graph)},
    )

    assert executed[0] == 2
    assert len(model.seen_messages) == 3
    # Closing round kept tools intact (G1 / X2) and set tool_choice="none".
    assert model.bound_calls[0]["tool_count"] == 1
    assert model.bound_calls[2]["tool_count"] == 1
    assert model.bound_calls[2].get("tool_choice") == "none"
    # System prompt remained unchanged across all calls (G1).
    sys_texts = [next((m.content for m in msgs if isinstance(m, SystemMessage)), None) for msgs in model.seen_messages]
    assert sys_texts[0] == sys_texts[1] == sys_texts[2]
    # Closing notice was present on the 3rd request only and never persisted into graph state (G1 / X3).
    assert "round budget" in str(model.seen_messages[2][-1].content).lower()
    assert not any(isinstance(m, HumanMessage) and "round budget" in str(m.content).lower() for m in result["messages"])
    assert result["messages"][-1].content == "Verified findings: step-1 and step-2 completed."
    state = get_iteration_closing_state()
    assert state is not None
    assert state.rounds_used == 2
    assert state.closing_completed is True
    assert state.closing_fallback_text is None


@pytest.mark.asyncio
async def test_defiant_closing_tool_calls_retry_once_then_fallback_without_executing_tools() -> None:
    """R1 (b), G2: defiant tool calls on closing round retry once, then return locale fallback with 0 tool execs."""
    executed = [0]
    tool = _make_work_tool(executed)
    model = _ScriptedToolModel(
        replies=[
            AIMessage(content="", tool_calls=[{"name": "work", "args": {}, "id": "c1"}]),
            AIMessage(content="", tool_calls=[{"name": "work", "args": {}, "id": "defiant-1"}]),
            AIMessage(content="", tool_calls=[{"name": "work", "args": {}, "id": "defiant-2"}]),
        ],
        bound_calls=[],
        seen_messages=[],
    )
    reset_iteration_closing_state(round_budget=1)
    graph = create_agent(model, [tool], middleware=[IterationClosingMiddleware()])

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="请帮我查一下这个公司")]},
        {"recursion_limit": graph_recursion_limit(1, graph)},
    )

    assert executed[0] == 1
    # 1 normal round + 1 closing attempt + 1 in-place retry = 3 model calls total (no extra graph steps).
    assert len(model.seen_messages) == 3
    final_msg = result["messages"][-1]
    assert isinstance(final_msg, AIMessage)
    assert not final_msg.tool_calls
    assert "轮数预算" in str(final_msg.content)
    state = get_iteration_closing_state()
    assert state is not None
    assert state.closing_completed is True
    assert state.closing_fallback_text == str(final_msg.content)


@pytest.mark.asyncio
async def test_defiant_closing_uses_english_fallback_for_english_user_query() -> None:
    """R1 (b): fallback language follows whether the latest user message contains Chinese."""
    executed = [0]
    tool = _make_work_tool(executed)
    model = _ScriptedToolModel(
        replies=[
            AIMessage(content="", tool_calls=[{"name": "work", "args": {}, "id": "c1"}]),
            AIMessage(content="", tool_calls=[{"name": "work", "args": {}, "id": "d1"}]),
            AIMessage(content="", tool_calls=[{"name": "work", "args": {}, "id": "d2"}]),
        ],
        bound_calls=[],
        seen_messages=[],
    )
    reset_iteration_closing_state(round_budget=1)
    graph = create_agent(model, [tool], middleware=[IterationClosingMiddleware()])

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="Check the quarterly report")]},
        {"recursion_limit": graph_recursion_limit(1, graph)},
    )

    assert executed[0] == 1
    final_msg = result["messages"][-1]
    assert isinstance(final_msg, AIMessage)
    assert not final_msg.tool_calls
    assert "round budget" in str(final_msg.content).lower()


@pytest.mark.asyncio
async def test_under_budget_requests_pass_through_unchanged() -> None:
    """R1 (c): runs finishing under budget leave request messages, tools, and tool_choice untouched."""
    received_requests: list[ModelRequest[None]] = []

    async def handler(req: ModelRequest[None]) -> ModelResponse[object]:
        received_requests.append(req)
        return ModelResponse(result=[AIMessage(content="Quick answer")])

    reset_iteration_closing_state(round_budget=5)
    mw = IterationClosingMiddleware()
    original = ModelRequest(
        model=AsyncMock(),
        messages=[HumanMessage(content="Hi")],
        tools=[_make_work_tool([0])],
        tool_choice="auto",
    )

    await mw.awrap_model_call(original, handler)

    assert len(received_requests) == 1
    assert received_requests[0] is original


@pytest.mark.asyncio
async def test_pre_call_blocked_tool_calls_still_count_as_rounds() -> None:
    """R1 (d): a model reply carrying tool_calls counts as a round even when pre-call middleware blocks execution."""
    blocked_calls = 0

    class _BlockAllTools(AgentMiddleware):
        async def awrap_tool_call(self, request: object, handler: object) -> ToolMessage:
            nonlocal blocked_calls
            _ = handler
            blocked_calls += 1
            call_id = str(getattr(request, "tool_call", {}).get("id", "blocked"))
            return ToolMessage(content="Blocked by policy", tool_call_id=call_id, status="error")

    executed = [0]
    tool = _make_work_tool(executed)
    model = _ScriptedToolModel(
        replies=[
            AIMessage(content="", tool_calls=[{"name": "work", "args": {}, "id": "b1"}]),
            AIMessage(content="", tool_calls=[{"name": "work", "args": {}, "id": "b2"}]),
            AIMessage(content="Cannot proceed because tool calls were blocked."),
        ],
        bound_calls=[],
        seen_messages=[],
    )
    reset_iteration_closing_state(round_budget=2)
    graph = create_agent(model, [tool], middleware=[_BlockAllTools(), IterationClosingMiddleware()])

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="Run tool")]},
        {"recursion_limit": graph_recursion_limit(2, graph)},
    )

    assert executed[0] == 0
    assert blocked_calls == 2
    assert result["messages"][-1].content == "Cannot proceed because tool calls were blocked."
    state = get_iteration_closing_state()
    assert state is not None
    assert state.rounds_used == 2
    assert state.closing_completed is True


@pytest.mark.asyncio
async def test_closing_suppresses_tool_start_chunks_while_active() -> None:
    """G2: defiant tool_call chunks streamed during a closing call never emit TOOL_START."""
    stats = AgentRunStatistics()
    chunk = AIMessage(content="", tool_calls=[{"name": "work", "args": {}, "id": "ghost"}])
    state = reset_iteration_closing_state(round_budget=1)
    state.closing_active = True
    try:
        assert is_iteration_closing_active() is True
        emitted = list(process_messages_chunk((chunk, {"langgraph_node": "model"}), stats, "msg-1"))
        assert emitted == []
    finally:
        state.closing_active = False


@pytest.mark.asyncio
async def test_goal_segment_passthrough_when_disabled_in_goal() -> None:
    """R1 (e): when enable_in_goal=False, an active goal segment bypasses closing cleanly."""
    provider = SimpleNamespace(get_active_goal=AsyncMock(return_value=SimpleNamespace(goal_id="g1")))
    set_goal_provider(provider)
    try:
        state = reset_iteration_closing_state(round_budget=1)
        state.rounds_used = 1
        mw = IterationClosingMiddleware(enable_in_goal=False)
        captured: list[ModelRequest[None]] = []

        async def handler(req: ModelRequest[None]) -> ModelResponse[object]:
            captured.append(req)
            return ModelResponse(result=[AIMessage(content="still working")])

        req = ModelRequest(
            model=AsyncMock(),
            messages=[HumanMessage(content="goal work")],
            tools=[_make_work_tool([0])],
            tool_choice="auto",
            runtime=SimpleNamespace(context={"session_id": "s1"}),
        )
        await mw.awrap_model_call(req, handler)
        assert captured[0] is req
        assert state.closing_completed is False
    finally:
        set_goal_provider(None)


def test_build_middlewares_places_iteration_closing_after_skill_attenuation() -> None:
    """E6: IterationClosingMiddleware sits after SkillAttenuationMiddleware so tool_choice='none' wins."""
    names = [m.name for m in build_middlewares(create_registry(), [])]
    assert "IterationClosingMiddleware" in names
    assert names.index("IterationClosingMiddleware") > names.index("SkillAttenuationMiddleware")


@pytest.mark.asyncio
async def test_stream_executor_proactive_closing_end_to_end_with_defiant_fallback() -> None:
    """Full StreamExecutor + LangGraph graph: defiant closing emits fallback MESSAGE, 0 closing tool_start, 1 limit event."""
    import asyncio
    from unittest.mock import MagicMock

    from myrm_agent_harness.agent.streaming.stream_executor import STREAM_DONE, StreamContext, StreamExecutor
    from myrm_agent_harness.agent.streaming.types import AgentEventType

    executed = [0]
    tool = _make_work_tool(executed)
    model = _ScriptedToolModel(
        replies=[
            AIMessage(content="", tool_calls=[{"name": "work", "args": {}, "id": "c1"}]),
            AIMessage(content="", tool_calls=[{"name": "work", "args": {}, "id": "defiant-1"}]),
            AIMessage(content="", tool_calls=[{"name": "work", "args": {}, "id": "defiant-2"}]),
        ],
        bound_calls=[],
        seen_messages=[],
    )
    reset_iteration_closing_state(round_budget=1)
    graph = create_agent(model, [tool], middleware=[IterationClosingMiddleware()])
    queue: asyncio.Queue[dict[str, object] | object] = asyncio.Queue()
    ctx = StreamContext(
        agent=graph,  # type: ignore[arg-type]
        agent_input={"messages": [HumanMessage(content="请总结最新结果")]},
        merged_context={"locale": "zh"},
        run_config={"recursion_limit": graph_recursion_limit(1, graph)},
        round_budget=1,
        stats=AgentRunStatistics(),
        message_id="msg-e2e-defiant",
        cancel_token=None,
        steering_token=None,
        source_tracker=MagicMock(),
        output_queue=queue,
        llm=None,
    )
    await StreamExecutor(ctx=ctx).execute()

    events: list[dict[str, object]] = []
    while not queue.empty():
        item = await queue.get()
        if item is STREAM_DONE:
            break
        if isinstance(item, dict):
            events.append(item)

    assert executed[0] == 1
    limit_events = [e for e in events if e["type"] == AgentEventType.ITERATION_LIMIT_REACHED.value]
    assert len(limit_events) == 1
    assert limit_events[0]["data"] == {"rounds_used": 1, "round_budget": 1}
    msg_events = [e for e in events if e["type"] == AgentEventType.MESSAGE.value]
    assert any("轮数预算" in str(e.get("data", "")) for e in msg_events)
    tool_step_ids = [
        e.get("tool_call_id") for e in events if e["type"] == AgentEventType.TASKS_STEPS.value and e.get("tool_call_id")
    ]
    assert tool_step_ids == ["c1"]
    # Only the 1 normal round's tool call produced tool_start; defiant closing calls produced none (G2).
    tool_starts = [e for e in events if e["type"] == AgentEventType.TOOL_START.value]
    assert len(tool_starts) <= 1
