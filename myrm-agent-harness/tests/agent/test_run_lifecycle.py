"""Tests for run_lifecycle module."""

from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.agent._internals.context_budget import (
    compute_context_budget_snapshot,
    resolve_context_budget_breakdown,
)
from myrm_agent_harness.agent._internals.run_lifecycle import (
    cleanup_run,
    collect_tracker_stats,
    post_run_events,
    setup_workspace,
)
from myrm_agent_harness.agent.streaming.types import AgentEventType
from myrm_agent_harness.agent.sub_agents.checkpoint.state_snapshot import (
    extract_checkpoint_state,
)
from myrm_agent_harness.agent.types import AgentRunStatistics, CompletionStatus

_MOD = "myrm_agent_harness.agent._internals.run_lifecycle"


class TestSetupWorkspace:
    @pytest.mark.asyncio
    async def test_raises_without_workspaces_root(self) -> None:
        with pytest.raises(ValueError, match="workspaces_storage_root"):
            await setup_workspace(executor=None, context={"session_id": "s1"})

    @pytest.mark.asyncio
    async def test_raises_without_session_id(self) -> None:
        with pytest.raises(ValueError, match="session_id"):
            await setup_workspace(
                executor=None,
                context={
                    "session_id": "",
                    "workspaces_storage_root": "/tmp/host-ws",
                },
            )

    @pytest.mark.asyncio
    async def test_raises_with_none_context(self) -> None:
        with pytest.raises(ValueError, match="workspaces_storage_root"):
            await setup_workspace(executor=None, context=None)

    @pytest.mark.asyncio
    async def test_creates_workspace_with_provided_executor(self) -> None:
        mock_svc = MagicMock()
        mock_svc.get_or_create = AsyncMock(return_value="ws_obj")
        mock_svc.get_workspace_absolute_path.return_value = "/tmp/ws"

        mock_executor = MagicMock()
        mock_executor.get_executor_name.return_value = "TestExecutor"

        fake_root = "/tmp/host-aggregate"
        with (
            patch(f"{_MOD}.create_workspace_service", return_value=mock_svc) as mock_fact,
            patch(f"{_MOD}.set_workspace_root"),
            patch("myrm_agent_harness.toolkits.code_execution.executors.base.set_executor"),
        ):
            ctx, exe = await setup_workspace(
                executor=mock_executor,
                context={
                    "session_id": "test_session",
                    "workspaces_storage_root": fake_root,
                },
            )

        assert ctx["workspace_path"] == "/tmp/ws"
        assert exe is mock_executor
        mock_executor.bind_workspace.assert_called_with("/tmp/ws")
        mock_fact.assert_called_once()
        call_kw = mock_fact.call_args.kwargs
        assert call_kw["root_dir"] == Path(fake_root).expanduser().resolve()

    @pytest.mark.asyncio
    async def test_auto_creates_executor(self) -> None:
        mock_svc = MagicMock()
        mock_svc.get_or_create = AsyncMock(return_value="ws_obj")
        mock_svc.get_workspace_absolute_path.return_value = "/tmp/ws"

        mock_executor = MagicMock()
        mock_executor.get_executor_name.return_value = "AutoExecutor"

        fake_root = "/tmp/host2"
        with (
            patch(f"{_MOD}.create_workspace_service", return_value=mock_svc),
            patch(f"{_MOD}.set_workspace_root"),
            patch(
                "myrm_agent_harness.toolkits.code_execution.create_executor",
                return_value=mock_executor,
            ),
            patch("myrm_agent_harness.toolkits.code_execution.executors.base.set_executor"),
        ):
            _ctx, exe = await setup_workspace(
                executor=None,
                context={"session_id": "s1", "workspaces_storage_root": fake_root},
            )

        assert exe is mock_executor


class TestCleanupRun:
    def _run_cleanup(self, **overrides: object) -> AgentRunStatistics:
        stats = AgentRunStatistics()
        defaults = {
            "stats": stats,
            "start_time": time.time() - 5.0,
            "cancel_token": None,
            "steering_token": None,
            "cancel_all_fn": lambda include_detached=True: 0,
        }
        defaults.update(overrides)

        with (
            patch(f"{_MOD}.set_tool_progress_sink"),
            patch(f"{_MOD}.set_cancel_token"),
            patch(f"{_MOD}.set_workspace_root"),
            patch(f"{_MOD}.collect_tracker_stats"),
            patch(f"{_MOD}.reset_token_tracker"),
            patch(f"{_MOD}.clear_pending_explicit_cache_snapshot"),
            patch("myrm_agent_harness.agent.middlewares.approval.set_security_config"),
            patch("myrm_agent_harness.toolkits.code_execution.executors.base.set_executor"),
        ):
            cleanup_run(**defaults)  # type: ignore[arg-type]

        return stats

    def test_basic_cleanup(self) -> None:
        stats = self._run_cleanup()
        assert stats.total_duration_seconds >= 4.0

    def test_cancels_children(self) -> None:
        cancel_fn = MagicMock(return_value=3)
        self._run_cleanup(cancel_all_fn=cancel_fn)
        cancel_fn.assert_called_once_with(include_detached=True)

    def test_normal_completion_preserves_detached_children(self) -> None:
        """A normally-finished parent run forwards include_detached=False so
        ``wait=False`` background children are not cancelled."""
        cancel_fn = MagicMock(return_value=0)
        self._run_cleanup(cancel_all_fn=cancel_fn, include_detached=False)
        cancel_fn.assert_called_once_with(include_detached=False)

    def test_clears_steering_token(self) -> None:
        mock_steering = MagicMock()
        with (
            patch(f"{_MOD}.set_tool_progress_sink"),
            patch(f"{_MOD}.set_cancel_token"),
            patch(f"{_MOD}.set_workspace_root"),
            patch(f"{_MOD}.collect_tracker_stats"),
            patch(f"{_MOD}.reset_token_tracker"),
            patch(f"{_MOD}.clear_pending_explicit_cache_snapshot"),
            patch("myrm_agent_harness.agent.middlewares.approval.set_security_config"),
            patch("myrm_agent_harness.toolkits.code_execution.executors.base.set_executor"),
            patch("myrm_agent_harness.utils.runtime.steering.set_steering_token") as mock_set_st,
        ):
            cleanup_run(
                stats=AgentRunStatistics(),
                start_time=time.time(),
                cancel_token=None,
                steering_token=mock_steering,
                cancel_all_fn=lambda include_detached=True: 0,
            )
        mock_set_st.assert_called_once_with(None)

    def test_clears_stashed_executor(self) -> None:
        with (
            patch(f"{_MOD}.set_tool_progress_sink"),
            patch(f"{_MOD}.set_cancel_token"),
            patch(f"{_MOD}.set_workspace_root"),
            patch(f"{_MOD}.collect_tracker_stats"),
            patch(f"{_MOD}.reset_token_tracker"),
            patch(f"{_MOD}.clear_pending_explicit_cache_snapshot"),
            patch("myrm_agent_harness.agent.middlewares.approval.set_security_config"),
            patch("myrm_agent_harness.toolkits.code_execution.executors.base.set_executor"),
            patch(
                "myrm_agent_harness.toolkits.code_execution.executors.base.clear_stashed_executor"
            ) as mock_clear_exec,
        ):
            cleanup_run(
                stats=AgentRunStatistics(),
                start_time=time.time(),
                cancel_token=None,
                steering_token=None,
                cancel_all_fn=lambda include_detached=True: 0,
                merged_context={"session_id": "sess-exec-cleanup"},
            )
        mock_clear_exec.assert_called_once_with("sess-exec-cleanup")

    def test_survives_cleanup_error(self) -> None:
        stats = AgentRunStatistics()
        with patch(f"{_MOD}.set_tool_progress_sink", side_effect=RuntimeError("boom")):
            cleanup_run(
                stats=stats,
                start_time=time.time(),
                cancel_token=None,
                steering_token=None,
                cancel_all_fn=lambda include_detached=True: 0,
            )


class TestCollectTrackerStats:
    def test_no_tracker(self) -> None:
        stats = AgentRunStatistics()
        with patch(f"{_MOD}.get_token_tracker", return_value=None):
            collect_tracker_stats(stats)
        assert stats.token_usage is None

    def test_with_tracker(self) -> None:
        stats = AgentRunStatistics()

        mock_usage = MagicMock()
        mock_usage.cached_tokens = 0
        mock_usage.to_dict.return_value = {}

        mock_tracker = MagicMock()
        mock_tracker.get_usage.return_value = mock_usage
        mock_tracker.total_cost_usd = 0.001
        mock_tracker.cost_status = "actual"
        mock_tracker.last_finish_reason = "stop"
        mock_tracker.model_usage = {}
        mock_tracker.usage = mock_usage

        with patch(f"{_MOD}.get_token_tracker", return_value=mock_tracker):
            collect_tracker_stats(stats)

        assert stats.token_usage is mock_usage
        assert stats.cost_usd == 0.001
        assert stats.cost_status == "actual"

    def test_with_model_usage_and_cache(self) -> None:
        stats = AgentRunStatistics()

        mock_usage = MagicMock()
        mock_usage.cached_tokens = 500
        mock_usage.get_cache_effectiveness.return_value = {
            "cache_hit_rate": 0.5,
            "cost_savings_pct": 0.3,
            "cost_savings_absolute": 150,
        }

        mock_model_usage = MagicMock()
        mock_model_usage.total_tokens = 100
        mock_model_usage.to_dict.return_value = {"total_tokens": 100}

        mock_tracker = MagicMock()
        mock_tracker.get_usage.return_value = mock_usage
        mock_tracker.total_cost_usd = 0.05
        mock_tracker.cost_status = "actual"
        mock_tracker.last_finish_reason = "stop"
        mock_tracker.model_usage = {"claude-3": mock_model_usage}
        mock_tracker.model_cost = {"claude-3": 0.05}
        mock_tracker.usage = mock_usage
        mock_tracker.call_count = 3
        mock_tracker.error_count = 0

        with patch(f"{_MOD}.get_token_tracker", return_value=mock_tracker):
            collect_tracker_stats(stats)

        assert stats.model_usage is not None
        assert "claude-3" in stats.model_usage
        assert stats.primary_model == "claude-3"


class TestPostRunEvents:
    @pytest.mark.asyncio
    async def test_cancelled_yields_nothing(self) -> None:
        stats = AgentRunStatistics(was_cancelled=True)
        events = [e async for e in post_run_events(stats, "msg1", {}, False, None)]
        assert events == []

    @pytest.mark.asyncio
    async def test_yields_message_end(self) -> None:
        stats = AgentRunStatistics()

        with (
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._mutation_verifier.format_mutation_failures",
                return_value=None,
            ),
        ):
            events = [e async for e in post_run_events(stats, "msg1", {}, False, None)]

        assert len(events) == 1
        assert events[0]["type"] == AgentEventType.MESSAGE_END.value

    @pytest.mark.asyncio
    async def test_includes_cost_info(self) -> None:
        mock_usage = MagicMock()
        mock_usage.to_dict.return_value = {"total_tokens": 100}

        stats = AgentRunStatistics(
            token_usage=mock_usage,
            cost_usd=0.05,
            cost_status="actual",
            primary_model="gpt-4",
        )

        with (
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._mutation_verifier.format_mutation_failures",
                return_value=None,
            ),
        ):
            events = [e async for e in post_run_events(stats, "msg1", {}, False, None)]

        end_event = events[-1]
        assert end_event["cost_usd"] == 0.05
        assert end_event["model"] == "gpt-4"

    @pytest.mark.asyncio
    async def test_includes_model_usage_in_event(self) -> None:
        mock_usage = MagicMock()
        mock_usage.to_dict.return_value = {"total_tokens": 100}

        stats = AgentRunStatistics(
            token_usage=mock_usage,
            model_usage={"gpt-4": {"total_tokens": 100, "cost_usd": 0.01}},
        )

        with (
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._mutation_verifier.format_mutation_failures",
                return_value=None,
            ),
        ):
            events = [e async for e in post_run_events(stats, "msg1", {}, False, None)]

        end_event = events[-1]
        assert "usage" in end_event
        assert "model_usage" in end_event["usage"]

    @pytest.mark.asyncio
    async def test_message_end_carries_the_completion_status_of_the_run(self) -> None:
        from myrm_agent_harness.agent.types import CompletionStatus

        stats = AgentRunStatistics(completion_status=CompletionStatus.TRUNCATED)

        with (
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._mutation_verifier.format_mutation_failures",
                return_value=None,
            ),
        ):
            events = [e async for e in post_run_events(stats, "msg1", {}, False, None)]

        assert events[-1]["completion_status"] == CompletionStatus.TRUNCATED.value

    @pytest.mark.asyncio
    async def test_message_end_includes_context_budget_breakdown(self) -> None:
        from myrm_agent_harness.core.events.types import ContextBudgetSnapshot

        stats = AgentRunStatistics(
            context_budget=ContextBudgetSnapshot(
                current_tokens=118_000,
                max_context_tokens=128_000,
                usage_percent=92.2,
                health_status="critical",
                messages_estimated_tokens=112_000,
                bound_tools_overhead_tokens=6_000,
                other_tokens=0,
            )
        )

        with (
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._mutation_verifier.format_mutation_failures",
                return_value=None,
            ),
            # The message-end builder resolves the tracker from its own module, so patching the
            # lifecycle module's imported name would leave the real ContextVar value in play.
            patch(
                "myrm_agent_harness.utils.token_economics.tracker.get_token_tracker",
                return_value=None,
            ),
        ):
            events = [e async for e in post_run_events(stats, "msg1", {}, False, None)]

        end_event = events[-1]
        budget = end_event["context_budget"]
        assert budget["current_tokens"] == 118_000
        assert budget["messages_estimated_tokens"] == 112_000
        assert budget["bound_tools_overhead_tokens"] == 6_000

    @pytest.mark.asyncio
    async def test_explicit_tracker_injects_token_economics(self) -> None:
        from myrm_agent_harness.utils.token_economics.tracker import TokenTracker

        stats = AgentRunStatistics()
        tracker = TokenTracker()
        tracker.record(
            {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            model_name="gpt-4",
            cost_usd=0.001,
            cost_status="actual",
        )

        with (
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._mutation_verifier.format_mutation_failures",
                return_value=None,
            ),
        ):
            events = [e async for e in post_run_events(stats, "msg1", {}, False, None, tracker=tracker)]

        end_event = events[-1]
        assert end_event["type"] == AgentEventType.MESSAGE_END.value
        assert end_event["token_economics"]["call_count"] == 1
        assert end_event["token_economics"]["total_cost_usd"] == 0.001
        assert end_event["token_economics"]["usage"]["total_tokens"] == 15

    @pytest.mark.asyncio
    async def test_no_tracker_omits_token_economics(self) -> None:
        stats = AgentRunStatistics()

        with (
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._mutation_verifier.format_mutation_failures",
                return_value=None,
            ),
            # The message-end builder resolves the tracker inside its own module, so patching the
            # lifecycle module's imported name would leave a live ContextVar value in play.
            patch(
                "myrm_agent_harness.utils.token_economics.tracker.get_token_tracker",
                return_value=None,
            ),
        ):
            events = [e async for e in post_run_events(stats, "msg1", {}, False, None)]

        end_event = events[-1]
        assert "token_economics" not in end_event

    """Tests for compute_context_budget_snapshot."""

    def _make_stats(self, prompt_tokens: int) -> AgentRunStatistics:
        mock_last_call = MagicMock()
        mock_last_call.prompt_tokens = prompt_tokens

        mock_usage = MagicMock()
        mock_usage.last_call = mock_last_call

        return AgentRunStatistics(token_usage=mock_usage)

    def test_returns_none_without_usage(self) -> None:
        stats = AgentRunStatistics()
        result = compute_context_budget_snapshot(stats, 128_000)
        assert result is None

    def test_returns_none_with_zero_prompt(self) -> None:
        stats = self._make_stats(0)
        result = compute_context_budget_snapshot(stats, 128_000)
        assert result is None

    def test_healthy_status(self) -> None:
        stats = self._make_stats(50_000)
        result = compute_context_budget_snapshot(stats, 128_000)
        assert result is not None
        assert result.current_tokens == 50_000
        assert result.max_context_tokens == 128_000
        assert result.health_status == "healthy"
        assert 39 <= result.usage_percent <= 40

    def test_warning_status_at_80_percent(self) -> None:
        stats = self._make_stats(80_000)
        result = compute_context_budget_snapshot(stats, 100_000)
        assert result is not None
        assert result.health_status == "warning"
        assert result.usage_percent == 80.0

    def test_critical_status_at_90_percent(self) -> None:
        stats = self._make_stats(90_000)
        result = compute_context_budget_snapshot(stats, 100_000)
        assert result is not None
        assert result.health_status == "critical"
        assert result.usage_percent == 90.0

    def test_fallback_to_128k_when_none(self) -> None:
        stats = self._make_stats(64_000)
        result = compute_context_budget_snapshot(stats, None)
        assert result is not None
        assert result.window_source == "unknown"
        assert result.max_context_tokens == 128_000
        assert result.usage_percent == 0.0
        assert result.health_status == "healthy"

    def test_small_model_16k(self) -> None:
        """GPT-3.5 with 16K context: 14K tokens should be critical."""
        stats = self._make_stats(14_400)
        result = compute_context_budget_snapshot(stats, 16_000)
        assert result is not None
        assert result.health_status == "critical"
        assert result.max_context_tokens == 16_000
        assert result.usage_percent == 90.0

    def test_large_model_200k(self) -> None:
        """Claude with 200K context: 100K tokens should be healthy."""
        stats = self._make_stats(100_000)
        result = compute_context_budget_snapshot(stats, 200_000)
        assert result is not None
        assert result.health_status == "healthy"
        assert result.usage_percent == 50.0

    def test_breakdown_fields_optional(self) -> None:
        stats = self._make_stats(118_000)
        result = compute_context_budget_snapshot(
            stats,
            128_000,
            messages_estimated_tokens=112_000,
            bound_tools_overhead_tokens=6_000,
            other_tokens=0,
        )
        assert result is not None
        payload = result.to_dict()
        assert payload["messages_estimated_tokens"] == 112_000
        assert payload["bound_tools_overhead_tokens"] == 6_000
        assert payload["other_tokens"] == 0

    def test_breakdown_omitted_when_none(self) -> None:
        stats = self._make_stats(50_000)
        result = compute_context_budget_snapshot(stats, 128_000)
        assert result is not None
        payload = result.to_dict()
        assert "messages_estimated_tokens" not in payload
        assert "bound_tools_overhead_tokens" not in payload

    def test_turn_count_passthrough_and_omitted_when_none(self) -> None:
        stats = self._make_stats(50_000)
        result = compute_context_budget_snapshot(
            stats,
            128_000,
            messages_estimated_tokens=40_000,
            turn_count=30,
        )
        assert result is not None
        assert result.turn_count == 30
        payload = result.to_dict()
        assert payload["turn_count"] == 30

        stats_no_turn = self._make_stats(50_000)
        result_no_turn = compute_context_budget_snapshot(stats_no_turn, 128_000)
        assert result_no_turn is not None
        assert result_no_turn.turn_count is None
        assert "turn_count" not in result_no_turn.to_dict()


class TestResolveContextBudgetBreakdown:
    @pytest.mark.asyncio
    async def test_returns_empty_without_messages_or_tools(self) -> None:
        result = await resolve_context_budget_breakdown(
            checkpointer=None,
            thread_id="t1",
            cached_tools=None,
            provider_prompt_tokens=50_000,
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_tools_only_breakdown(self) -> None:
        tool = MagicMock()
        tool.description = "x" * 100
        result = await resolve_context_budget_breakdown(
            checkpointer=None,
            thread_id="t1",
            cached_tools=[tool],
            provider_prompt_tokens=10_000,
        )
        assert result["bound_tools_overhead_tokens"] > 0
        assert result["messages_estimated_tokens"] == 0
        assert result["other_tokens"] >= 0

    @pytest.mark.asyncio
    async def test_messages_and_tools_with_other_remainder(self) -> None:
        from langchain_core.messages import HumanMessage

        messages = [HumanMessage(content="hello world")]
        # langgraph's Checkpoint is a TypedDict -> a plain dict at runtime. The
        # mock must mirror that shape: an attribute-style double would re-encode
        # the very mistake this test exists to catch.
        checkpointer = AsyncMock()
        checkpointer.aget = AsyncMock(return_value={"channel_values": {"messages": messages}})

        tool = MagicMock()
        tool.description = "read files"
        result = await resolve_context_budget_breakdown(
            checkpointer=checkpointer,
            thread_id="thread-1",
            cached_tools=[tool],
            provider_prompt_tokens=50_000,
        )
        assert result["messages_estimated_tokens"] > 0
        assert result["bound_tools_overhead_tokens"] > 0
        assert result["turn_count"] == 1
        assert result["other_tokens"] == max(
            0,
            50_000 - result["messages_estimated_tokens"] - result["bound_tools_overhead_tokens"],
        )
        checkpointer.aget.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_turn_count_counts_only_human_messages(self) -> None:
        from langchain_core.messages import AIMessage, HumanMessage

        messages = [
            HumanMessage(content="first"),
            AIMessage(content="reply one"),
            HumanMessage(content="second"),
            AIMessage(content="reply two"),
            HumanMessage(content="third"),
        ]
        checkpointer = AsyncMock()
        checkpointer.aget = AsyncMock(return_value={"channel_values": {"messages": messages}})

        result = await resolve_context_budget_breakdown(
            checkpointer=checkpointer,
            thread_id="thread-1",
            cached_tools=None,
            provider_prompt_tokens=10_000,
        )
        assert result["turn_count"] == 3

    @pytest.mark.asyncio
    async def test_checkpointer_error_still_returns_tools_breakdown(self) -> None:
        checkpointer = AsyncMock()
        checkpointer.aget = AsyncMock(side_effect=RuntimeError("checkpoint unavailable"))

        tool = MagicMock()
        tool.description = "search the web"
        result = await resolve_context_budget_breakdown(
            checkpointer=checkpointer,
            thread_id="thread-1",
            cached_tools=[tool],
            provider_prompt_tokens=8_000,
        )
        assert result["bound_tools_overhead_tokens"] > 0
        assert result["messages_estimated_tokens"] == 0
        assert result["other_tokens"] > 0
        assert "turn_count" not in result

    @pytest.mark.asyncio
    async def test_fine_grained_breakdown_with_merged_context_and_tool_categories(self) -> None:
        from langchain_core.messages import HumanMessage

        messages = [HumanMessage(content="test prompt")]
        checkpointer = AsyncMock()
        checkpointer.aget = AsyncMock(return_value={"channel_values": {"messages": messages}})

        mcp_tool = MagicMock()
        mcp_tool.name = "mcp__github__create_issue"
        mcp_tool.description = "create issue"

        skill_tool = MagicMock()
        skill_tool.name = "skill__analysis__execute"
        skill_tool.description = "execute skill"

        builtin_tool = MagicMock()
        builtin_tool.name = "web_search"
        builtin_tool.description = "search web"

        merged_context = (
            "<system_prompt>You are an expert assistant.</system_prompt>\n"
            "<memory_context>User prefers TypeScript.</memory_context>\n"
            "<workspace_rules>Follow strict lint rules.</workspace_rules>"
        )

        result = await resolve_context_budget_breakdown(
            checkpointer=checkpointer,
            thread_id="thread-fine-grained",
            cached_tools=[mcp_tool, skill_tool, builtin_tool],
            provider_prompt_tokens=80_000,
            merged_context=merged_context,
        )

        assert result["system_prompt_tokens"] > 0
        assert result["memory_tokens"] > 0
        assert result["workspace_rules_tokens"] > 0
        assert result["mcp_tools_tokens"] > 0
        assert result["skills_tools_tokens"] > 0
        assert result["builtin_tools_tokens"] > 0
        assert result["bound_tools_overhead_tokens"] == (
            result["mcp_tools_tokens"] + result["skills_tools_tokens"] + result["builtin_tools_tokens"]
        )
        assert result["messages_estimated_tokens"] > 0


class TestExtractCheckpointState:
    """Checkpoint-state extraction must read langgraph's real payload shape.

    ``aget()`` returns a dict-typed Checkpoint, so a mapping lookup is the only
    working access path; the payload shapes here mirror what langgraph hands back.
    """

    @pytest.mark.asyncio
    async def test_none_checkpointer_yields_empty_state(self) -> None:
        state = await extract_checkpoint_state(
            checkpointer=None,
            last_context=None,
            last_run_stats=None,
            thread_id="thread-1",
        )

        assert state["messages"] == []
        assert state["last_tool"] is None
        assert state["progress"] == 0.0

    @pytest.mark.asyncio
    async def test_messages_are_extracted_and_last_tool_detected(self) -> None:
        from langchain_core.messages import AIMessage, HumanMessage

        messages = [
            HumanMessage(content="read the file"),
            AIMessage(
                content="",
                tool_calls=[{"name": "file_read_tool", "args": {}, "id": "call-1"}],
            ),
        ]
        checkpointer = AsyncMock()
        checkpointer.aget = AsyncMock(return_value={"channel_values": {"messages": messages}})

        state = await extract_checkpoint_state(
            checkpointer=checkpointer,
            last_context={"goal": "demo"},
            last_run_stats=None,
            thread_id="thread-1",
        )

        assert len(state["messages"]) == 2
        assert state["last_tool"] == "file_read_tool"
        assert state["context"] == {"goal": "demo"}

    @pytest.mark.asyncio
    async def test_aget_failure_degrades_to_empty_messages(self) -> None:
        checkpointer = AsyncMock()
        checkpointer.aget = AsyncMock(side_effect=RuntimeError("checkpoint unavailable"))

        state = await extract_checkpoint_state(
            checkpointer=checkpointer,
            last_context=None,
            last_run_stats=None,
            thread_id="thread-1",
        )

        assert state["messages"] == []

    @pytest.mark.asyncio
    async def test_stats_are_projected_from_last_run_stats(self) -> None:
        stats = AgentRunStatistics(
            total_duration_seconds=2.5,
            completion_status=CompletionStatus.COMPLETE,
        )

        state = await extract_checkpoint_state(
            checkpointer=None,
            last_context=None,
            last_run_stats=stats,
            thread_id="thread-1",
        )

        assert state["stats"]["status"] == "complete"
        assert state["progress"] == 1.0


async def _async_gen(items: list[object]):
    for item in items:
        yield item


class TestPostRunEventsDisclosure:
    """The per-turn disclosure payload rides the message_end event exactly once."""

    @pytest.mark.asyncio
    async def test_attaches_disclosure_payload_once(self) -> None:
        from myrm_agent_harness.agent.meta_tools.file_ops.observers.snapshot_observer import (
            set_current_message_id,
        )
        from myrm_agent_harness.agent.middlewares.completion.completion_guard.state import (
            publish_disclosure,
        )

        # Bind an explicit turn id: the unbound slot is process-wide and any earlier test may
        # have left a payload there, which would make this assertion depend on test ordering.
        set_current_message_id("msg-disclosure-once")
        publish_disclosure(
            deliverable_tier={"tier": "VERIFIED", "evidence": {"verification_count": 1}},
            staged_artifacts=[{"filename": "draft.py", "relative_path": ".myrm/staged_artifacts/draft.py"}],
        )

        stats = AgentRunStatistics()
        with patch(
            "myrm_agent_harness.agent.middlewares.tooling._mutation_verifier.format_mutation_failures",
            return_value=None,
        ):
            events = [e async for e in post_run_events(stats, "msg-disclosure-once", {}, False, None)]
            again = [e async for e in post_run_events(stats, "msg-disclosure-once", {}, False, None)]

        message_end = next(e for e in events if e["type"] == AgentEventType.MESSAGE_END.value)
        assert message_end["deliverable_tier"]["tier"] == "VERIFIED"
        assert message_end["staged_artifacts"][0]["filename"] == "draft.py"

        second_end = next(e for e in again if e["type"] == AgentEventType.MESSAGE_END.value)
        assert "deliverable_tier" not in second_end
        assert "staged_artifacts" not in second_end

    @pytest.mark.asyncio
    async def test_message_end_without_disclosure_has_no_keys(self) -> None:
        stats = AgentRunStatistics()
        with patch(
            "myrm_agent_harness.agent.middlewares.tooling._mutation_verifier.format_mutation_failures",
            return_value=None,
        ):
            events = [e async for e in post_run_events(stats, "msg-without-disclosure", {}, False, None)]

        message_end = next(e for e in events if e["type"] == AgentEventType.MESSAGE_END.value)
        assert "deliverable_tier" not in message_end
        assert "staged_artifacts" not in message_end
