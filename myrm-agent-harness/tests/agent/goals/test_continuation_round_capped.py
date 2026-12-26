"""Tests for goal-segment round capping and pending-steering boundary on proactive closing (R4)."""

from __future__ import annotations

from collections.abc import Sequence
from types import SimpleNamespace

import pytest
from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import StructuredTool

from myrm_agent_harness.agent._internals._agent_helpers import graph_recursion_limit
from myrm_agent_harness.agent.goals.continuation import check_continuation
from myrm_agent_harness.agent.goals.types import Goal, GoalBudget, GoalStatus
from myrm_agent_harness.agent.middlewares._session_context import set_goal_provider
from myrm_agent_harness.agent.middlewares.iteration_closing_middleware import (
    IterationClosingMiddleware,
    get_iteration_closing_state,
    reset_iteration_closing_state,
)
from myrm_agent_harness.utils.runtime.steering import SteeringToken, set_steering_token


class _InMemoryGoalProvider:
    """Minimal GoalProvider fake supporting check_continuation and active goal lookup."""

    def __init__(self, goal: Goal) -> None:
        self._goal = goal
        self._suppressed = False
        self.status_updates: list[GoalStatus] = []

    async def get_active_goal(self, session_id: str) -> Goal | None:
        return self._goal if self._goal.session_id == session_id and self._goal.status == GoalStatus.ACTIVE else None

    async def get_latest_goal(self, session_id: str) -> Goal | None:
        return self._goal if self._goal.session_id == session_id else None

    async def get_goal(self, goal_id: str) -> Goal | None:
        return self._goal if self._goal.goal_id == goal_id else None

    async def account_usage(
        self,
        goal_id: str,
        *,
        token_delta: int = 0,
        cost_delta: float = 0.0,
        time_delta_seconds: int = 0,
        turn_delta: int = 0,
    ) -> object:
        _ = goal_id
        self._goal.tokens_used += token_delta
        self._goal.cost_usd += cost_delta
        self._goal.time_used_seconds += time_delta_seconds
        self._goal.turns_used += turn_delta
        return SimpleNamespace(goal=self._goal, status_changed=False, budget_exhausted=False)

    async def record_progress(self, goal_id: str, *, made_progress: bool) -> Goal:
        _ = goal_id
        self._goal.no_progress_streak = 0 if made_progress else self._goal.no_progress_streak + 1
        return self._goal

    async def suppress_continuation(self, session_id: str) -> None:
        _ = session_id
        self._suppressed = True

    async def is_continuation_suppressed(self, session_id: str) -> bool:
        _ = session_id
        return self._suppressed

    async def reset_suppression(self, session_id: str) -> None:
        _ = session_id
        self._suppressed = False

    async def update_status(self, goal_id: str, status: GoalStatus) -> None:
        _ = goal_id
        self._goal.status = status
        self.status_updates.append(status)


class _ScriptedModel(BaseChatModel):
    replies: list[AIMessage]
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted-goal-model"

    def bind_tools(self, tools: Sequence[object], **kwargs: object) -> _ScriptedModel:
        _ = (tools, kwargs)
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: object = None,
        **kwargs: object,
    ) -> ChatResult:
        _ = (messages, stop, run_manager, kwargs)
        idx = min(self.calls, len(self.replies) - 1)
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=self.replies[idx])])


def _work_tool(counter: list[int]) -> StructuredTool:
    async def work() -> str:
        counter[0] += 1
        return f"done-{counter[0]}"

    return StructuredTool.from_function(coroutine=work, name="work", description="Run one step.")


@pytest.mark.asyncio
async def test_check_continuation_stops_with_budget_verdict_when_segment_round_capped() -> None:
    """R4: segment_round_capped stops goal continuation immediately with verdict='budget', not failure."""
    goal = Goal(
        goal_id="g-round-cap",
        session_id="sess-1",
        objective="Research a complex topic",
        status=GoalStatus.ACTIVE,
        budget=GoalBudget(max_turns=10),
    )
    provider = _InMemoryGoalProvider(goal)

    decision = await check_continuation(
        goal_provider=provider,  # type: ignore[arg-type]
        session_id="sess-1",
        cancel_token=None,
        steering_token=None,
        collected_messages=[HumanMessage(content="go"), AIMessage(content="Closing summary of progress.")],
        tools_called_this_turn=True,
        net_tokens_this_turn=100,
        cost_this_turn=0.01,
        time_this_turn_seconds=5,
        segment_round_capped=True,
    )

    assert decision.should_continue is False
    assert decision.verdict == "budget"
    assert goal.status == GoalStatus.BUDGET_LIMITED
    assert GoalStatus.BUDGET_LIMITED in provider.status_updates


@pytest.mark.asyncio
async def test_goal_segment_ends_after_closing_reply_and_sets_segment_round_capped() -> None:
    """R4: an active goal hitting round budget delivers its closing reply, sets segment_round_capped, and does not continue."""
    goal = Goal(
        goal_id="g-single-seg",
        session_id="sess-goal",
        objective="Complete one bounded segment",
        status=GoalStatus.ACTIVE,
        budget=GoalBudget(max_turns=5),
    )
    provider = _InMemoryGoalProvider(goal)
    set_goal_provider(provider)
    try:
        executed = [0]
        tool = _work_tool(executed)
        model = _ScriptedModel(
            replies=[
                AIMessage(content="", tool_calls=[{"name": "work", "args": {}, "id": "c1"}]),
                AIMessage(content="Segment closing summary."),
            ],
            calls=0,
        )
        reset_iteration_closing_state(round_budget=1)
        graph = create_agent(model, [tool], middleware=[IterationClosingMiddleware()])

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="Start goal")]},
            {"recursion_limit": graph_recursion_limit(1, graph)},
            context={"session_id": "sess-goal"},
        )

        assert executed[0] == 1
        assert model.calls == 2
        assert result["messages"][-1].content == "Segment closing summary."
        state = get_iteration_closing_state()
        assert state is not None
        assert state.closing_completed is True
        assert state.segment_round_capped is True

        decision = await check_continuation(
            goal_provider=provider,  # type: ignore[arg-type]
            session_id="sess-goal",
            cancel_token=None,
            steering_token=None,
            collected_messages=list(result["messages"]),
            tools_called_this_turn=True,
            net_tokens_this_turn=50,
            cost_this_turn=0.0,
            time_this_turn_seconds=2,
            segment_round_capped=state.segment_round_capped,
        )
        assert decision.should_continue is False
        assert decision.verdict == "budget"
    finally:
        set_goal_provider(None)


@pytest.mark.asyncio
async def test_pending_steering_at_round_budget_skips_closing_call() -> None:
    """R4: when steering is pending at round budget exhaustion, abefore_model jumps to end with 0 closing model call."""
    steering = SteeringToken()
    set_steering_token(steering)
    try:
        executed = [0]

        async def work_and_steer() -> str:
            executed[0] += 1
            steering.steer("Actually switch to option B")
            return "step-1-result"

        tool = StructuredTool.from_function(coroutine=work_and_steer, name="work", description="Run and steer.")
        model = _ScriptedModel(
            replies=[
                AIMessage(content="", tool_calls=[{"name": "work", "args": {}, "id": "c1"}]),
                AIMessage(content="Closing call that should NEVER run"),
            ],
            calls=0,
        )
        reset_iteration_closing_state(round_budget=1)
        graph = create_agent(model, [tool], middleware=[IterationClosingMiddleware()])

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="Do option A")]},
            {"recursion_limit": graph_recursion_limit(1, graph)},
        )

        assert executed[0] == 1
        assert model.calls == 1
        state = get_iteration_closing_state()
        assert state is not None
        assert state.steering_deferred_closing is True
        assert state.closing_completed is False
        # Graph ended cleanly on the ToolMessage (no dangling tool call).
        assert result["messages"][-1].type == "tool"
    finally:
        set_steering_token(None)


@pytest.mark.asyncio
async def test_non_goal_run_does_not_set_segment_round_capped() -> None:
    """R4: non-goal runs keep R1 behavior and leave segment_round_capped False."""
    set_goal_provider(None)
    executed = [0]
    tool = _work_tool(executed)
    model = _ScriptedModel(
        replies=[
            AIMessage(content="", tool_calls=[{"name": "work", "args": {}, "id": "c1"}]),
            AIMessage(content="Normal closing reply."),
        ],
        calls=0,
    )
    reset_iteration_closing_state(round_budget=1)
    graph = create_agent(model, [tool], middleware=[IterationClosingMiddleware()])

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="Normal query")]},
        {"recursion_limit": graph_recursion_limit(1, graph)},
    )

    assert result["messages"][-1].content == "Normal closing reply."
    state = get_iteration_closing_state()
    assert state is not None
    assert state.closing_completed is True
    assert state.segment_round_capped is False


@pytest.mark.asyncio
async def test_stream_executor_goal_mode_stops_after_one_capped_segment() -> None:
    """R4 end-to-end: StreamExecutor in goal mode runs exactly 1 segment, emits budget verdict + 1 limit event."""
    import asyncio
    from unittest.mock import MagicMock

    from myrm_agent_harness.agent.streaming.stream_executor import STREAM_DONE, StreamContext, StreamExecutor
    from myrm_agent_harness.agent.streaming.types import AgentEventType
    from myrm_agent_harness.agent.types import AgentRunStatistics

    goal = Goal(
        goal_id="g-e2e-1seg",
        session_id="sess-e2e-goal",
        objective="Finish bounded goal",
        status=GoalStatus.ACTIVE,
        budget=GoalBudget(max_turns=5),
    )
    provider = _InMemoryGoalProvider(goal)
    set_goal_provider(provider)
    try:
        executed = [0]
        tool = _work_tool(executed)
        model = _ScriptedModel(
            replies=[
                AIMessage(content="", tool_calls=[{"name": "work", "args": {}, "id": "c1"}]),
                AIMessage(content="Goal segment wrapped up cleanly."),
            ],
            calls=0,
        )
        reset_iteration_closing_state(round_budget=1)
        graph = create_agent(model, [tool], middleware=[IterationClosingMiddleware()])
        queue: asyncio.Queue[dict[str, object] | object] = asyncio.Queue()
        ctx = StreamContext(
            agent=graph,  # type: ignore[arg-type]
            agent_input={"messages": [HumanMessage(content="Execute goal")]},
            merged_context={"session_id": "sess-e2e-goal", "locale": "en"},
            run_config={"recursion_limit": graph_recursion_limit(1, graph)},
            round_budget=1,
            stats=AgentRunStatistics(),
            message_id="msg-goal-e2e",
            cancel_token=None,
            steering_token=None,
            source_tracker=MagicMock(),
            output_queue=queue,
            goal_provider=provider,  # type: ignore[arg-type]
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
        assert model.calls == 2
        assert goal.turns_used == 1
        assert goal.status == GoalStatus.BUDGET_LIMITED
        limit_events = [e for e in events if e["type"] == AgentEventType.ITERATION_LIMIT_REACHED.value]
        assert len(limit_events) == 1
        assert limit_events[0]["data"] == {"rounds_used": 1, "round_budget": 1}
        goal_events = [e for e in events if e["type"] == AgentEventType.GOAL_STATUS.value]
        assert len(goal_events) == 1
        assert goal_events[0]["data"]["verdict"] == "budget"  # type: ignore[index]
        assert goal_events[0]["data"]["should_continue"] is False  # type: ignore[index]
    finally:
        set_goal_provider(None)


@pytest.mark.asyncio
async def test_goal_closing_reply_runs_security_guardrail_and_skips_completion_rejection(tmp_path: object) -> None:
    """R4 security/guard ordering: a goal closing reply still gets canary-scrubbed and is not re-looped by CompletionGuard."""
    from pathlib import Path

    from myrm_agent_harness.agent._internals._agent_build import build_middlewares, create_registry
    from myrm_agent_harness.agent.middlewares._session_context import set_canary_token
    from tests.support.shipped_graph import shipped_session

    canary = "canary-goal-closing-secret-999"
    goal = Goal(
        goal_id="g-shipped-sec",
        session_id="sess-shipped-sec",
        objective="Check latest weather",
        status=GoalStatus.ACTIVE,
        budget=GoalBudget(max_turns=5),
    )
    provider = _InMemoryGoalProvider(goal)
    executed = [0]
    tool = _work_tool(executed)
    model = _ScriptedModel(
        replies=[
            AIMessage(content="", tool_calls=[{"name": "work", "args": {}, "id": "c1"}]),
            AIMessage(content=f"Latest result is {canary} (verified)."),
        ],
        calls=0,
    )
    with shipped_session(Path(str(tmp_path))):
        set_canary_token(canary)
        set_goal_provider(provider)
        try:
            reset_iteration_closing_state(round_budget=1)
            graph = create_agent(
                model,
                [tool],
                middleware=build_middlewares(create_registry(), []),
            )
            result = await graph.ainvoke(
                {"messages": [HumanMessage(content="What is the latest live score today?")]},
                {"recursion_limit": graph_recursion_limit(1, graph)},
                context={"session_id": "sess-shipped-sec"},
            )
            state = get_iteration_closing_state()
        finally:
            set_goal_provider(None)

    assert executed[0] == 1
    assert model.calls == 2
    final_text = str(result["messages"][-1].content)
    assert canary not in final_text
    assert state is not None
    assert state.closing_completed is True
    assert state.segment_round_capped is True
