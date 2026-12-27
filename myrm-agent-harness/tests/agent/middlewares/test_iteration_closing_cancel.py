"""Tests for cancellation priority and event idempotency on proactive iteration closing (R6, G3, G4)."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from langchain.agents.middleware import ModelRequest, ModelResponse
from langchain_core.messages import HumanMessage
from langchain_core.tools import StructuredTool
from langgraph.errors import GraphRecursionError

from myrm_agent_harness.agent.middlewares.iteration_closing_middleware import (
    IterationClosingMiddleware,
    get_iteration_closing_state,
    reset_iteration_closing_state,
)
from myrm_agent_harness.agent.streaming.stream_executor import StreamContext, StreamExecutor
from myrm_agent_harness.agent.streaming.types import AgentEventType
from myrm_agent_harness.agent.types import AgentRunStatistics
from myrm_agent_harness.utils.runtime.cancellation import (
    CancellationToken,
    OperationCancelledError,
    set_cancel_token,
)


def _dummy_tool() -> StructuredTool:
    async def noop() -> str:
        return "ok"

    return StructuredTool.from_function(coroutine=noop, name="noop", description="No-op tool.")


def _make_executor(
    *,
    cancel_token: CancellationToken | None = None,
    round_budget: int = 2,
) -> tuple[StreamExecutor, StreamContext]:
    queue: asyncio.Queue[dict[str, object] | object] = asyncio.Queue()
    ctx = StreamContext(
        agent=MagicMock(),
        agent_input={"messages": [HumanMessage(content="test")]},
        merged_context={"locale": "en"},
        run_config={"recursion_limit": 40},
        round_budget=round_budget,
        stats=AgentRunStatistics(),
        message_id="msg-cancel-test",
        cancel_token=cancel_token,
        steering_token=None,
        source_tracker=MagicMock(),
        output_queue=queue,
        llm=None,
    )
    return StreamExecutor(ctx=ctx), ctx


async def _drain_events(ctx: StreamContext) -> list[dict[str, object]]:
    events: list[dict[str, object]] = []
    while not ctx.output_queue.empty():
        item = await ctx.output_queue.get()
        if isinstance(item, dict):
            events.append(item)
    return events


@pytest.mark.asyncio
async def test_cancellation_during_closing_propagates_without_retry_or_fallback() -> None:
    """G4: OperationCancelledError raised in the closing call propagates untouched with no retry or fallback."""
    calls = 0

    async def handler(req: ModelRequest[None]) -> ModelResponse[object]:
        nonlocal calls
        _ = req
        calls += 1
        raise OperationCancelledError("User stopped run")

    state = reset_iteration_closing_state(round_budget=1)
    state.rounds_used = 1
    mw = IterationClosingMiddleware()
    req = ModelRequest(
        model=AsyncMock(),
        messages=[HumanMessage(content="work")],
        tools=[_dummy_tool()],
    )

    with pytest.raises(OperationCancelledError):
        await mw.awrap_model_call(req, handler)

    assert calls == 1
    assert state.closing_completed is False
    assert state.closing_fallback_text is None
    assert state.closing_active is False


@pytest.mark.asyncio
async def test_cancellation_before_closing_aborts_before_calling_model() -> None:
    """G4: if cancel token is already cancelled at budget exhaustion, closing call never runs."""
    token = CancellationToken()
    token.cancel("stop")
    set_cancel_token(token)
    try:
        handler = AsyncMock()
        state = reset_iteration_closing_state(round_budget=1)
        state.rounds_used = 1
        mw = IterationClosingMiddleware()
        req = ModelRequest(model=AsyncMock(), messages=[HumanMessage(content="work")], tools=[_dummy_tool()])

        with pytest.raises(OperationCancelledError):
            await mw.awrap_model_call(req, handler)

        handler.assert_not_awaited()
        assert state.closing_completed is False
    finally:
        set_cancel_token(None)


@pytest.mark.asyncio
async def test_cancelled_run_emits_no_iteration_limit_event_or_fallback() -> None:
    """R6, G4: cancelled turns never emit ITERATION_LIMIT_REACHED or fallback message."""
    token = CancellationToken()
    token.cancel("user_stop")
    executor, ctx = _make_executor(cancel_token=token, round_budget=2)
    ctx.stats.was_cancelled = True

    state = reset_iteration_closing_state(round_budget=2)
    state.rounds_used = 2
    state.closing_completed = True
    state.closing_fallback_text = "Should never be emitted"

    handled = await executor._handle_proactive_iteration_closing()
    assert handled is False

    # Safety-net GraphRecursionError path also suppresses events when cancelled.
    await executor._handle_iteration_limit(GraphRecursionError("limit"), [], input_message_count=0)
    await executor._compactor.flush()

    events = await _drain_events(ctx)
    assert [e for e in events if e["type"] == AgentEventType.ITERATION_LIMIT_REACHED.value] == []
    assert [e for e in events if e["type"] == AgentEventType.MESSAGE.value] == []


@pytest.mark.asyncio
async def test_iteration_limit_event_is_emitted_at_most_once_per_run() -> None:
    """R6, G3: proactive closing + repeated calls or safety-net fallback emit ITERATION_LIMIT_REACHED once."""
    executor, ctx = _make_executor(round_budget=3)
    state = reset_iteration_closing_state(round_budget=3)
    state.rounds_used = 3
    state.closing_completed = True
    state.closing_fallback_text = "Fallback summary"

    assert await executor._handle_proactive_iteration_closing() is True
    # Re-entering proactive closing or safety-net handler must not emit a duplicate event.
    assert await executor._handle_proactive_iteration_closing() is True
    await executor._handle_iteration_limit(GraphRecursionError("late fuse"), [], input_message_count=0)
    await executor._compactor.flush()

    events = await _drain_events(ctx)
    limit_events = [e for e in events if e["type"] == AgentEventType.ITERATION_LIMIT_REACHED.value]
    assert len(limit_events) == 1
    assert limit_events[0]["data"] == {"rounds_used": 3, "round_budget": 3}

    # Closing fallback was emitted once on the first call, not duplicated on the second proactive call.
    closing_fallback_msgs = [
        e for e in events if e["type"] == AgentEventType.MESSAGE.value and e["data"] == "Fallback summary"
    ]
    assert len(closing_fallback_msgs) == 1
    assert get_iteration_closing_state() is state
    assert state.limit_event_emitted is True


@pytest.mark.asyncio
async def test_closing_provider_error_propagates_and_emits_no_limit_event() -> None:
    """R6: non-cancel closing errors propagate untouched and emit no ITERATION_LIMIT_REACHED."""

    async def failing_handler(req: ModelRequest[None]) -> ModelResponse[object]:
        _ = req
        raise RuntimeError("401 Unauthorized")

    state = reset_iteration_closing_state(round_budget=1)
    state.rounds_used = 1
    mw = IterationClosingMiddleware()
    req = ModelRequest(model=AsyncMock(), messages=[HumanMessage(content="work")], tools=[_dummy_tool()])

    with pytest.raises(RuntimeError, match="401 Unauthorized"):
        await mw.awrap_model_call(req, failing_handler)

    assert state.closing_completed is False
    executor, ctx = _make_executor(round_budget=1)
    assert await executor._handle_proactive_iteration_closing() is False
    await executor._compactor.flush()
    assert await _drain_events(ctx) == []
