"""Tests for context_budget module (ContextBudget, calculate_context_budget, format_budget_log)."""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from myrm_agent_harness.agent.context_management.infra.context_budget import (
    ContextBudget,
    ContextHealthStatus,
    calculate_context_budget,
    estimate_processor_context_tokens,
    format_budget_log,
    resolve_budget_kwargs_from_metadata,
)
from myrm_agent_harness.agent.context_management.infra.schemas import ContextConfig

CT = 50_000  # compress_threshold for max_context_tokens=100_000
ST = 90_000  # summarize_trigger_threshold for max_context_tokens=100_000


@pytest.fixture
def config() -> ContextConfig:
    return ContextConfig(max_context_tokens=100_000, compress_min_save=3000)


def _budget(current: int, config: ContextConfig) -> ContextBudget:
    return ContextBudget(
        current_tokens=current,
        compress_threshold=CT,
        summarize_threshold=ST,
        config=config,
    )


class TestContextHealthStatus:
    def test_enum_values(self) -> None:
        assert ContextHealthStatus.HEALTHY == "healthy"
        assert ContextHealthStatus.WARNING == "warning"
        assert ContextHealthStatus.CRITICAL == "critical"


class TestContextBudget:
    def test_healthy_status(self, config: ContextConfig) -> None:
        b = _budget(10_000, config)
        assert b.health_status == ContextHealthStatus.HEALTHY
        assert b.compress_usage == pytest.approx(0.2)
        assert b.summarize_usage == pytest.approx(10_000 / ST)

    def test_warning_status(self, config: ContextConfig) -> None:
        b = _budget(45_000, config)
        assert b.health_status == ContextHealthStatus.WARNING
        assert b.compress_usage == pytest.approx(0.9)

    def test_critical_status(self, config: ContextConfig) -> None:
        assert _budget(80_000, config).health_status == ContextHealthStatus.CRITICAL

    def test_remaining_until_compress(self, config: ContextConfig) -> None:
        assert _budget(30_000, config).remaining_until_compress == 20_000

    def test_remaining_until_compress_overflow(self, config: ContextConfig) -> None:
        assert _budget(60_000, config).remaining_until_compress == 0

    def test_remaining_until_summarize(self, config: ContextConfig) -> None:
        assert _budget(70_000, config).remaining_until_summarize == 20_000

    def test_remaining_ratio(self, config: ContextConfig) -> None:
        assert _budget(45_000, config).remaining_ratio == pytest.approx(1.0 - 45_000 / ST)

    def test_remaining_ratio_overflow(self, config: ContextConfig) -> None:
        assert _budget(100_000, config).remaining_ratio == 0.0

    def test_zero_thresholds(self, config: ContextConfig) -> None:
        b = ContextBudget(
            current_tokens=100,
            compress_threshold=0,
            summarize_threshold=0,
            config=config,
        )
        assert b.compress_usage == 0.0
        assert b.summarize_usage == 0.0
        assert b.remaining_ratio == 1.0

    def test_dynamic_compress_min_save_plenty_of_space(self, config: ContextConfig) -> None:
        assert _budget(10_000, config).get_dynamic_compress_min_save() == 3000

    def test_dynamic_compress_min_save_moderate(self, config: ContextConfig) -> None:
        assert _budget(63_000, config).get_dynamic_compress_min_save() == int(3000 * 0.6)

    def test_dynamic_compress_min_save_tight(self, config: ContextConfig) -> None:
        assert _budget(79_000, config).get_dynamic_compress_min_save() == int(3000 * 0.4)

    def test_dynamic_compress_min_save_emergency(self, config: ContextConfig) -> None:
        assert _budget(86_000, config).get_dynamic_compress_min_save() == max(500, int(3000 * 0.2))

    def test_calculate_dynamic_thresholds_early(self, config: ContextConfig) -> None:
        threshold, min_save = _budget(5_000, config).calculate_dynamic_thresholds(turn_count=3)
        assert threshold == CT
        assert min_save == 3000

    def test_calculate_dynamic_thresholds_relaxed(self, config: ContextConfig) -> None:
        threshold, _ = _budget(20_000, config).calculate_dynamic_thresholds(turn_count=10, estimated_remaining_turns=10)
        assert threshold == CT

    def test_calculate_dynamic_thresholds_moderate_urgency(self, config: ContextConfig) -> None:
        threshold, _ = _budget(50_000, config).calculate_dynamic_thresholds(turn_count=10, estimated_remaining_turns=10)
        assert threshold < CT

    def test_calculate_dynamic_thresholds_high_urgency(self, config: ContextConfig) -> None:
        threshold, _ = _budget(80_000, config).calculate_dynamic_thresholds(turn_count=10, estimated_remaining_turns=10)
        assert threshold < CT

    def test_calculate_dynamic_thresholds_very_high_urgency(self, config: ContextConfig) -> None:
        threshold, _ = _budget(85_000, config).calculate_dynamic_thresholds(turn_count=10, estimated_remaining_turns=20)
        assert threshold == int(CT * 0.50)

    def test_to_dict(self, config: ContextConfig) -> None:
        d = _budget(30_000, config).to_dict()
        assert d["current_tokens"] == 30_000
        assert d["compress_threshold"] == CT
        assert d["summarize_threshold"] == ST
        assert "compress_usage_percent" in d
        assert "health_status" in d
        assert "dynamic_compress_min_save" in d

    def test_to_progress_bar(self, config: ContextConfig) -> None:
        bar = _budget(45_000, config).to_progress_bar()
        assert "█" in bar and "░" in bar and "tokens" in bar

    def test_to_progress_bar_emoji(self, config: ContextConfig) -> None:
        assert "" in _budget(10_000, config).to_progress_bar()
        assert "" in _budget(42_000, config).to_progress_bar()
        assert "" in _budget(80_000, config).to_progress_bar()

    def test_to_detailed_view(self, config: ContextConfig) -> None:
        view = _budget(45_000, config).to_detailed_view()
        assert "CONTEXT BUDGET" in view
        assert "Compress" in view
        assert "Summarize" in view

    def test_summarize_usage_when_current_tokens_none(self, config: ContextConfig) -> None:
        """current_tokens=None short-circuits summarize_usage to 0.0."""
        b = ContextBudget(
            current_tokens=None,
            compress_threshold=CT,
            summarize_threshold=ST,
            config=config,
        )
        assert b.summarize_usage == 0.0
        assert b.remaining_ratio == 1.0

    def test_dynamic_thresholds_when_no_tokens_measured(self, config: ContextConfig) -> None:
        """avg_tokens_per_turn=0 makes estimated_remaining_tokens<=0 -> urgency=2.0."""
        b = ContextBudget(
            current_tokens=0,
            compress_threshold=CT,
            summarize_threshold=ST,
            config=config,
        )
        threshold, min_save = b.calculate_dynamic_thresholds(turn_count=10, estimated_remaining_turns=10)
        # urgency=2.0 is not >2.0, so it falls into the >1.0 branch (0.80 factor).
        assert threshold == int(CT * 0.80)
        assert min_save == int(3000 * 0.80)

    def test_dynamic_thresholds_medium_urgency(self, config: ContextConfig) -> None:
        """urgency in (1.0, 2.0] applies the 0.80 factor."""
        # current=30k -> avg=3k/turn; estimated=30k; remaining=90k-30k=60k
        # urgency=60k/30k=2.0 -> strictly >1.0 branch (0.80 factor)
        b = _budget(30_000, config)
        threshold, min_save = b.calculate_dynamic_thresholds(turn_count=10, estimated_remaining_turns=10)
        assert threshold == int(CT * 0.80)
        assert min_save == int(3000 * 0.80)


class TestCalculateContextBudget:
    def test_with_messages(self) -> None:
        messages = [HumanMessage(content="Hello"), AIMessage(content="Hi there")]
        budget = calculate_context_budget(messages)
        assert budget.current_tokens > 0
        assert budget.compress_threshold > 0

    def test_with_custom_config(self, config: ContextConfig) -> None:
        budget = calculate_context_budget([HumanMessage(content="Hello")], config=config)
        assert budget.compress_threshold == CT
        assert budget.summarize_threshold == ST  # 100_000 * 0.9 = 90_000

    def test_with_tool_overhead_and_provider_tokens(self) -> None:
        messages = [HumanMessage(content="Hello")]
        budget = calculate_context_budget(
            messages,
            bound_tool_overhead_tokens=6000,
            last_provider_prompt_tokens=65000,
        )
        assert budget.current_tokens >= 65000


class TestResolveBudgetKwargsFromMetadata:
    def test_extracts_overhead_and_provider_tokens(self) -> None:
        kwargs = resolve_budget_kwargs_from_metadata(
            {
                "bound_tool_overhead_tokens": 5923,
                "last_provider_prompt_tokens": 118_000,
                "turn_count": 12,
            }
        )
        assert kwargs == {
            "bound_tool_overhead_tokens": 5923,
            "last_provider_prompt_tokens": 118_000,
        }

    def test_ignores_invalid_metadata(self) -> None:
        assert resolve_budget_kwargs_from_metadata({}) == {"bound_tool_overhead_tokens": 0}
        assert resolve_budget_kwargs_from_metadata({"bound_tool_overhead_tokens": "bad"}) == {
            "bound_tool_overhead_tokens": 0
        }


class TestEstimateProcessorContextTokens:
    def test_uses_provider_prompt_tokens_as_floor(self) -> None:
        messages = [HumanMessage(content="hi")]
        total = estimate_processor_context_tokens(
            messages,
            {
                "bound_tool_overhead_tokens": 6000,
                "last_provider_prompt_tokens": 118_000,
            },
        )
        assert total == 118_000


class TestFormatBudgetLog:
    def test_healthy_format(self, config: ContextConfig) -> None:
        log = format_budget_log(_budget(10_000, config))
        assert "" in log and "Context Budget" in log

    def test_warning_format(self, config: ContextConfig) -> None:
        assert "" in format_budget_log(_budget(42_000, config))

    def test_critical_format(self, config: ContextConfig) -> None:
        assert "" in format_budget_log(_budget(80_000, config))


class TestResolveContextBudgetMetadata:
    def test_reads_tracker_usage_last_call(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from unittest.mock import MagicMock

        from myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_helpers import (
            resolve_context_budget_metadata,
        )
        from myrm_agent_harness.utils.token_economics.tracker import (
            TokenTracker,
            TokenUsage,
        )

        tracker = TokenTracker()
        tracker.usage.last_call = TokenUsage(prompt_tokens=42_000)
        monkeypatch.setattr(
            "myrm_agent_harness.utils.token_economics.tracker.get_token_tracker",
            lambda: tracker,
        )

        request = MagicMock()
        request.tools = []
        metadata = resolve_context_budget_metadata(request)
        assert metadata["last_provider_prompt_tokens"] == 42_000


class TestResolveContextBudgetBreakdownFineGrained:
    @pytest.mark.asyncio
    async def test_fine_grained_breakdown_with_merged_context(self) -> None:
        from myrm_agent_harness.agent._internals.context_budget import (
            resolve_context_budget_breakdown,
        )

        class MockTool:
            def __init__(self, name: str, description: str):
                self.name = name
                self.description = description

        tools = [
            MockTool("mcp__fetch_data", "Fetch data from MCP server"),
            MockTool("skill_code_analysis", "Analyze repository source code"),
            MockTool("file_read", "Read file contents"),
        ]

        merged_ctx = {
            "system_prompt": "You are a helpful AI coding assistant with deep knowledge.",
            "memory_context": "User prefers concise responses and dark theme UI.",
            "workspace_rules": "Rule 1: Always write tests before deployment.",
        }

        result = await resolve_context_budget_breakdown(
            checkpointer=None,
            thread_id="test_thread_123",
            cached_tools=tools,
            provider_prompt_tokens=5000,
            merged_context=merged_ctx,
        )

        assert result["bound_tools_overhead_tokens"] > 0
        assert result["mcp_tools_tokens"] > 0
        assert result["skills_tools_tokens"] > 0
        assert result["builtin_tools_tokens"] > 0
        assert result["system_prompt_tokens"] > 0
        assert result["memory_tokens"] > 0
        assert result["workspace_rules_tokens"] > 0
        assert result["other_tokens"] >= 0

    @pytest.mark.asyncio
    async def test_dict_tool_name_is_categorized(self) -> None:
        from myrm_agent_harness.agent._internals.context_budget import (
            resolve_context_budget_breakdown,
        )

        tools = [
            {
                "function": {
                    "name": "mcp__fetch_data",
                    "description": "Fetch data from an MCP server",
                    "parameters": {"type": "object", "properties": {}},
                }
            }
        ]
        result = await resolve_context_budget_breakdown(
            checkpointer=None,
            thread_id="dict_tool_thread",
            cached_tools=tools,
            provider_prompt_tokens=1000,
            merged_context=None,
        )
        assert result["mcp_tools_tokens"] > 0
        assert result["bound_tools_overhead_tokens"] == result["mcp_tools_tokens"]


class TestContextWindowSsotAndThreeStateSnapshot:
    def test_context_config_none_uses_unified_128k_ssot(self) -> None:
        from myrm_agent_harness.api.config import DEFAULT_MAX_CONTEXT_TOKENS

        assert DEFAULT_MAX_CONTEXT_TOKENS == 128_000
        cfg = ContextConfig(max_context_tokens=None)
        assert cfg.proactive_reset_threshold == int(DEFAULT_MAX_CONTEXT_TOKENS * 0.4)
        assert cfg.compress_threshold == int(DEFAULT_MAX_CONTEXT_TOKENS * 0.5)
        assert cfg.summarize_trigger_threshold == int(DEFAULT_MAX_CONTEXT_TOKENS * 0.9)

    def test_compute_snapshot_three_state_window_source(self) -> None:
        from unittest.mock import MagicMock

        from myrm_agent_harness.agent._internals.context_budget import (
            compute_context_budget_snapshot,
            resolve_budget_window_for_runtime,
        )
        from myrm_agent_harness.agent.types import AgentRunStatistics
        from myrm_agent_harness.api.config import DEFAULT_MAX_CONTEXT_TOKENS

        mock_last_call = MagicMock()
        mock_last_call.prompt_tokens = 96_000
        mock_usage = MagicMock()
        mock_usage.last_call = mock_last_call
        stats = AgentRunStatistics(token_usage=mock_usage)

        declared = compute_context_budget_snapshot(stats, 200_000, window_source="declared")
        assert declared is not None
        assert declared.window_source == "declared"
        assert declared.usage_percent == pytest.approx(48.0)
        assert declared.to_dict()["window_source"] == "declared"

        inferred = compute_context_budget_snapshot(stats, 163_840, window_source="catalog_inferred")
        assert inferred is not None
        assert inferred.window_source == "catalog_inferred"
        assert inferred.to_dict()["window_source"] == "catalog_inferred"

        unknown = compute_context_budget_snapshot(stats, None)
        assert unknown is not None
        assert unknown.window_source == "unknown"
        assert unknown.max_context_tokens == DEFAULT_MAX_CONTEXT_TOKENS
        assert unknown.usage_percent == 0.0
        assert unknown.health_status == "healthy"
        assert unknown.to_dict()["window_source"] == "unknown"

        assert resolve_budget_window_for_runtime({"window_source": "unknown"}, None) == (None, "unknown")
        assert resolve_budget_window_for_runtime(
            {"max_context_tokens": 163_840, "window_source": "catalog_inferred"},
            None,
        ) == (163_840, "catalog_inferred")
