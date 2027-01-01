"""Tests for summarize processor circuit breaker logic and deterministic fallback."""

from unittest.mock import AsyncMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

import myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor as _sp
from myrm_agent_harness.agent.context_management.infra.schemas import (
    ContextConfig,
    StructuredSummary,
)
from myrm_agent_harness.agent.context_management.pipeline.base import ProcessorContext
from myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor import (
    MAX_CONSECUTIVE_SUMMARIZE_FAILURES,
    SummarizeProcessor,
    _build_deterministic_summary,
    _classify_error_type,
    _extract_focus_topic,
    _get_failures,
    _is_circuit_open,
    _is_half_open_probe,
    _record_fallback_call,
    _set_failures,
)
from myrm_agent_harness.observability.metrics.circuit_breaker_metrics import (
    circuit_breaker_state,
)


@pytest.fixture(autouse=True)
def reset_circuit_breaker():
    _set_failures(0)
    _sp.circuit_breaker._fallback_calls = 0
    _sp.circuit_breaker._circuit_open_time = None
    _sp.processor._skip_next_api_token_check = False
    circuit_breaker_state.labels(component="summarize").set(0)
    yield
    _set_failures(0)
    _sp.circuit_breaker._fallback_calls = 0
    _sp.circuit_breaker._circuit_open_time = None
    _sp.processor._skip_next_api_token_check = False
    circuit_breaker_state.labels(component="summarize").set(0)


class TestSummarizeProcessorCircuitBreaker:
    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.guard.generate_structured_summary"
    )
    async def test_auth_failure_trips_circuit_breaker_immediately(self, mock_generate):
        mock_generate.side_effect = Exception("401 Unauthorized")
        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="test")],
            user_query="test",
            user_id="test",
            chat_id="test",
            llm=AsyncMock(),
        )

        result = await processor.process(context)

        assert _get_failures() == MAX_CONSECUTIVE_SUMMARIZE_FAILURES
        cb_labeled = circuit_breaker_state.labels(component="summarize")
        if hasattr(cb_labeled, "_value"):
            assert cb_labeled._value.get() == 2.0

        # Check that deterministic fallback was used
        assert any("fallback" in m.content.lower() for m in result.messages)

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.circuit_breaker.time.time"
    )
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.guard.generate_structured_summary"
    )
    async def test_cooldown_recovery(self, mock_generate, mock_time):
        mock_generate.side_effect = Exception("timeout")
        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="test")],
            user_query="test",
            user_id="test",
            chat_id="test",
            llm=AsyncMock(),
        )

        # Trip the circuit breaker
        mock_time.return_value = 1000.0
        for _ in range(MAX_CONSECUTIVE_SUMMARIZE_FAILURES):
            await processor.process(context)

        assert _get_failures() == MAX_CONSECUTIVE_SUMMARIZE_FAILURES
        cb_labeled = circuit_breaker_state.labels(component="summarize")
        if hasattr(cb_labeled, "_value"):
            assert cb_labeled._value.get() == 2.0

        # Advance time past cooldown (1800 seconds)
        mock_time.return_value = 1000.0 + 1801.0

        # Next call should attempt recovery
        from myrm_agent_harness.agent.context_management.infra.schemas import (
            StructuredSummary,
        )

        mock_generate.side_effect = None
        mock_generate.return_value = ([], StructuredSummary(user_goal="test"))

        await processor.process(context)

        assert _get_failures() == 0
        cb_labeled2 = circuit_breaker_state.labels(component="summarize")
        if hasattr(cb_labeled2, "_value"):
            assert cb_labeled2._value.get() == 0.0


class TestClassifyErrorType:
    def test_auth_error(self) -> None:
        assert _classify_error_type(Exception("401 Unauthorized")) == "auth"
        assert _classify_error_type(Exception("Invalid API Key")) == "auth"

    def test_permanent_error(self) -> None:
        assert _classify_error_type(Exception("model not found")) == "permanent"
        assert _classify_error_type(Exception("does not exist")) == "permanent"

    def test_permanent_by_status_code(self) -> None:
        exc = Exception("error")
        exc.status_code = 404  # type: ignore[attr-defined]
        assert _classify_error_type(exc) == "permanent"

    def test_transient_error(self) -> None:
        assert _classify_error_type(Exception("connection timeout")) == "transient"
        assert _classify_error_type(Exception("some random error")) == "transient"


class TestExtractFocusTopic:
    def test_with_valid_intent(self) -> None:
        metadata: dict[str, object] = {"compression_intent": {"user_goal_hint": "安全模块"}}
        assert _extract_focus_topic(metadata) == "安全模块"

    def test_with_empty_hint(self) -> None:
        metadata: dict[str, object] = {"compression_intent": {"user_goal_hint": ""}}
        assert _extract_focus_topic(metadata) == ""

    def test_without_intent(self) -> None:
        assert _extract_focus_topic({}) == ""

    def test_non_dict_intent(self) -> None:
        metadata: dict[str, object] = {"compression_intent": "not a dict"}
        assert _extract_focus_topic(metadata) == ""


class TestBuildDeterministicSummary:
    def test_basic_extraction(self) -> None:
        messages = [
            HumanMessage(content="实现JWT认证"),
            AIMessage(content="好的，已完成JWT认证"),
        ]
        summary = _build_deterministic_summary(messages, {})
        assert "JWT" in summary.user_goal
        assert "JWT" in summary.active_task
        assert summary.last_action != ""

    def test_compacted_pattern_extraction(self) -> None:
        messages = [
            HumanMessage(content="查看文件"),
            AIMessage(content="COMPACTED: read_file(src/main.py) 内容..."),
        ]
        summary = _build_deterministic_summary(messages, {})
        assert any("read_file" in a for a in summary.completed_actions)

    def test_snapshot_path_from_metadata(self) -> None:
        messages = [HumanMessage(content="test")]
        metadata: dict[str, object] = {"context_snapshot_path": "/tmp/snapshot.json"}
        summary = _build_deterministic_summary(messages, metadata)
        assert summary.context_dump_path == "/tmp/snapshot.json"

    def test_long_goal_truncation(self) -> None:
        long_msg = "x" * 500
        messages = [HumanMessage(content=long_msg)]
        summary = _build_deterministic_summary(messages, {})
        assert len(summary.active_task) <= 301

    def test_empty_messages(self) -> None:
        summary = _build_deterministic_summary([], {})
        assert "Unable to extract" in summary.user_goal

    def test_multimodal_goal_uses_visible_text_only(self) -> None:
        image = {"type": "image_url", "image_url": {"url": "data:image/png;base64," + "iVBORw0KGgo" * 500}}
        messages = [
            HumanMessage(content=[image, {"type": "text", "text": "fix this error"}]),
            AIMessage(content=[{"type": "text", "text": "done"}]),
        ]
        summary = _build_deterministic_summary(messages, {})
        assert summary.active_task == "fix this error"
        assert summary.user_goal.endswith("fix this error")
        assert summary.last_action == "done"
        assert "base64" not in summary.user_goal + summary.active_task + summary.last_action


class TestSummarizeProcessorShouldProcess:
    @pytest.mark.asyncio
    async def test_skip_when_summary_exists(self) -> None:
        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="test")],
            user_query="test",
            user_id="test",
            chat_id="test",
            llm=AsyncMock(),
        )
        context.structured_summary = StructuredSummary(user_goal="already done")
        assert await processor.should_process(context) is False

    @pytest.mark.asyncio
    async def test_skip_for_cache_preservation_resume(self) -> None:
        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="test")],
            user_query="test",
            user_id="test",
            chat_id="test",
            llm=AsyncMock(),
        )
        context.is_resume = True
        result = await processor.process(context)
        assert result.messages == context.messages

    @pytest.mark.asyncio
    async def test_no_llm_uses_deterministic_fallback(self) -> None:
        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="test message content")],
            user_query="test",
            user_id="test",
            chat_id="test",
            llm=None,
        )
        result = await processor.process(context)
        assert any("fallback" in m.content.lower() for m in result.messages)
        assert result.metadata.get("summarize_fallback_used") is True

    @pytest.mark.asyncio
    async def test_fallback_deduplicates_protected_head(self) -> None:
        """Regression: fallback rebuild must deduplicate messages already in protected head."""
        summary_block = HumanMessage(
            content=(
                "[Previous conversation summary]\n<!-- SUMMARY_JSON\n"
                '{"user_goal": "g", "active_task": "", "completed_actions": [], "key_findings": [],'
                ' "errors_and_fixes": [], "files_modified": [], "last_action": ""}\n-->'
            )
        )
        messages = [
            SystemMessage(content="system prompt " * 50),
            summary_block,
            HumanMessage(content="first user instruction " * 200),
            AIMessage(content="first response " * 200),
            HumanMessage(content="second user " * 500),
            AIMessage(content="second response " * 500),
            HumanMessage(content="third user " * 800),
            AIMessage(content="third response " * 800),
        ]
        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=messages,
            user_query="test",
            user_id="test",
            chat_id="test",
            llm=None,
        )
        result = await processor.process(context)

        ids = [id(m) for m in result.messages]
        assert len(ids) == len(set(ids)), "fallback rebuild must not duplicate protected-head messages"
        # Protected head (system + first real user turn) retained exactly once
        assert messages[0] in result.messages
        assert messages[2] in result.messages
        assert messages[3] in result.messages
        # Stale summary block must not leak into the rebuilt list
        assert not any(
            "Previous conversation summary" in m.content for m in result.messages if isinstance(m.content, str)
        )

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.guard.generate_structured_summary"
    )
    async def test_successful_llm_summary(self, mock_generate) -> None:
        summary = StructuredSummary(user_goal="目标", last_action="完成")
        mock_generate.return_value = ([HumanMessage(content="summary msg")], summary)
        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="test")],
            user_query="test",
            user_id="test",
            chat_id="test",
            llm=AsyncMock(),
        )
        result = await processor.process(context)
        assert result.structured_summary is not None
        assert result.structured_summary.user_goal == "目标"

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.guard.generate_structured_summary"
    )
    async def test_transient_failure_increments_counter(self, mock_generate) -> None:
        mock_generate.side_effect = Exception("connection refused")
        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="test")],
            user_query="test",
            user_id="test",
            chat_id="test",
            llm=AsyncMock(),
        )
        prev = _get_failures()
        await processor.process(context)
        assert _get_failures() == prev + 1

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.guard.generate_structured_summary"
    )
    async def test_focus_topic_passed_through(self, mock_generate) -> None:
        summary = StructuredSummary(user_goal="目标", last_action="完成")
        mock_generate.return_value = ([HumanMessage(content="s")], summary)
        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="test")],
            user_query="test",
            user_id="test",
            chat_id="test",
            llm=AsyncMock(),
            metadata={"compression_intent": {"user_goal_hint": "安全"}},
        )
        await processor.process(context)
        call_kwargs = mock_generate.call_args[1]
        assert call_kwargs.get("focus_topic") == "安全"


class TestSetFailuresCooldown:
    """Cover _set_failures tiered cooldown branches."""

    def test_auth_cooldown(self) -> None:
        _set_failures(MAX_CONSECUTIVE_SUMMARIZE_FAILURES, "auth")
        assert _sp.circuit_breaker._circuit_cooldown_seconds == 1800

    def test_permanent_cooldown(self) -> None:
        _set_failures(MAX_CONSECUTIVE_SUMMARIZE_FAILURES, "permanent")
        assert _sp.circuit_breaker._circuit_cooldown_seconds == 600

    def test_transient_cooldown(self) -> None:
        _set_failures(MAX_CONSECUTIVE_SUMMARIZE_FAILURES, "transient")
        assert _sp.circuit_breaker._circuit_cooldown_seconds == 60

    def test_below_threshold_no_open_time(self) -> None:
        _set_failures(1)
        assert _sp.circuit_breaker._circuit_open_time is None or _sp.circuit_breaker._summarize_failures == 1


class TestIsCircuitOpen:
    """Cover _is_circuit_open branches."""

    def test_below_threshold_returns_false(self) -> None:
        _set_failures(0)
        assert _is_circuit_open() is False

    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.circuit_breaker.time.time"
    )
    def test_open_sets_time_on_first_call(self, mock_time) -> None:
        mock_time.return_value = 5000.0
        _set_failures(MAX_CONSECUTIVE_SUMMARIZE_FAILURES)
        _sp.circuit_breaker._circuit_open_time = None
        assert _is_circuit_open() is True
        assert _sp.circuit_breaker._circuit_open_time == 5000.0

    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.circuit_breaker.time.time"
    )
    def test_within_cooldown_stays_open(self, mock_time) -> None:
        mock_time.return_value = 5000.0
        _set_failures(MAX_CONSECUTIVE_SUMMARIZE_FAILURES, "transient")
        _sp.circuit_breaker._circuit_open_time = 4950.0
        assert _is_circuit_open() is True

    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.circuit_breaker.time.time"
    )
    def test_past_cooldown_resets(self, mock_time) -> None:
        mock_time.return_value = 10000.0
        _set_failures(MAX_CONSECUTIVE_SUMMARIZE_FAILURES, "transient")
        _sp.circuit_breaker._circuit_open_time = 5000.0
        _sp.circuit_breaker._circuit_cooldown_seconds = 60
        assert _is_circuit_open() is False
        assert _get_failures() == 0


class TestIsHalfOpenProbe:
    """Cover _is_half_open_probe logic."""

    def test_zero_calls_not_probe(self) -> None:
        _sp.circuit_breaker._fallback_calls = 0
        assert _is_half_open_probe() is False

    def test_odd_calls_not_probe(self) -> None:
        _sp.circuit_breaker._fallback_calls = 1
        assert _is_half_open_probe() is False

    def test_even_calls_is_probe(self) -> None:
        _sp.circuit_breaker._fallback_calls = 2
        assert _is_half_open_probe() is True


class TestShouldBypassForHotCache:
    """Cover _should_bypass_for_hot_cache branches."""

    def test_above_90_percent_never_bypass(self) -> None:
        processor = SummarizeProcessor()
        context = ProcessorContext(messages=[], user_query="t", metadata={"last_activity_time": 0.0})
        assert processor._should_bypass_for_hot_cache(context, 120000) is False

    @patch("myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor.time.time")
    def test_recent_activity_bypasses(self, mock_time) -> None:
        mock_time.return_value = 1000.0
        processor = SummarizeProcessor()
        context = ProcessorContext(messages=[], user_query="t", metadata={"last_activity_time": 999.0})
        assert processor._should_bypass_for_hot_cache(context, 50000) is True

    @patch("myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor.time.time")
    def test_old_activity_no_bypass(self, mock_time) -> None:
        mock_time.return_value = 1000.0
        processor = SummarizeProcessor()
        context = ProcessorContext(messages=[], user_query="t", metadata={"last_activity_time": 100.0})
        assert processor._should_bypass_for_hot_cache(context, 50000) is False

    def test_no_activity_time_no_bypass(self) -> None:
        processor = SummarizeProcessor()
        context = ProcessorContext(messages=[], user_query="t", metadata={})
        assert processor._should_bypass_for_hot_cache(context, 50000) is False


class TestShouldProcessBranches:
    """Cover should_process branches beyond existing tests."""

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor.should_summarize",
        return_value=False,
    )
    async def test_should_summarize_false_returns_false(self, _mock) -> None:
        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="test")],
            user_query="test",
        )
        assert await processor.should_process(context) is False

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor.estimate_processor_context_tokens",
        return_value=50000,
    )
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor.should_summarize",
        return_value=True,
    )
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor.time.time",
        return_value=1000.0,
    )
    async def test_hot_cache_bypass_sets_debt(self, _t, _ss, _et) -> None:
        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="test")],
            user_query="test",
            metadata={"last_activity_time": 999.5},
        )
        result = await processor.should_process(context)
        assert result is False
        assert context.metadata.get("compaction_debt_pending") is True

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor.should_summarize",
        return_value=True,
    )
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor.time.time",
        return_value=1000.0,
    )
    async def test_hot_cache_does_not_bypass_when_full_context_over_90_percent(self, _t, _ss) -> None:
        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="short")],
            user_query="test",
            metadata={
                "last_activity_time": 999.5,
                "bound_tool_overhead_tokens": 6000,
                "last_provider_prompt_tokens": 118_000,
            },
        )
        assert await processor.should_process(context) is True
        assert context.metadata.get("compaction_debt_pending") is not True

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor.estimate_processor_context_tokens",
        return_value=50000,
    )
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor.should_summarize",
        return_value=True,
    )
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor.time.time",
        return_value=10000.0,
    )
    async def test_cold_cache_triggers_summarize(self, _t, _ss, _et) -> None:
        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="test")],
            user_query="test",
            metadata={"last_activity_time": 1.0},
        )
        assert await processor.should_process(context) is True

    @pytest.mark.asyncio
    async def test_skip_next_api_token_check_flag(self) -> None:
        _sp.processor._skip_next_api_token_check = True
        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="test")],
            user_query="test",
        )
        await processor.should_process(context)
        assert _sp.processor._skip_next_api_token_check is False


class TestProcessNotifyCompaction:
    """Verify notify_compaction() is called in both success and fallback paths."""

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.guard.generate_structured_summary"
    )
    @patch("myrm_agent_harness.agent.context_management.infra.cache_break_detector.get_cache_break_detector")
    async def test_success_path_calls_notify_compaction(self, mock_detector_fn, mock_generate) -> None:
        mock_detector = AsyncMock()
        mock_detector.notify_compaction = lambda: None
        mock_detector_fn.return_value = mock_detector

        summary = StructuredSummary(user_goal="test goal")
        mock_generate.return_value = ([HumanMessage(content="s")], summary)

        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="test")],
            user_query="test",
            user_id="test",
            chat_id="test",
            llm=AsyncMock(),
        )
        result = await processor.process(context)
        assert result.structured_summary is not None
        mock_detector_fn.assert_called()

    @pytest.mark.asyncio
    @patch("myrm_agent_harness.agent.context_management.infra.cache_break_detector.get_cache_break_detector")
    async def test_fallback_path_calls_notify_compaction(self, mock_detector_fn) -> None:
        mock_detector = AsyncMock()
        mock_detector.notify_compaction = lambda: None
        mock_detector_fn.return_value = mock_detector

        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="test content here")],
            user_query="test",
            user_id="test",
            chat_id="test",
            llm=None,
        )
        result = await processor.process(context)
        assert result.metadata.get("summarize_fallback_used") is True
        mock_detector_fn.assert_called()

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.guard.generate_structured_summary"
    )
    async def test_success_path_sets_last_summarized_message_id(self, mock_generate) -> None:
        summary = StructuredSummary(user_goal="goal")
        mock_generate.return_value = ([HumanMessage(content="s")], summary)

        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="test")],
            user_query="test",
            user_id="test",
            chat_id="test",
            llm=AsyncMock(),
            metadata={"last_message_db_id": "msg-123"},
        )
        result = await processor.process(context)
        assert result.last_summarized_message_id == "msg-123"

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.guard.generate_structured_summary"
    )
    async def test_success_path_sets_skip_flag(self, mock_generate) -> None:
        summary = StructuredSummary(user_goal="goal")
        mock_generate.return_value = ([HumanMessage(content="s")], summary)

        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="test")],
            user_query="test",
            llm=AsyncMock(),
        )
        await processor.process(context)
        assert _sp.processor._skip_next_api_token_check is True


class TestProcessHITLSkip:
    """Cover HITL session skip path."""

    @pytest.mark.asyncio
    async def test_hitl_session_skips_processing(self) -> None:
        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="test")],
            user_query="test",
            merged_context={"hitl_session_active": True},
        )
        result = await processor.process(context)
        assert result.messages == [HumanMessage(content="test")]


class TestProcessPermanentError:
    """Cover permanent error classification in process exception handling."""

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.guard.generate_structured_summary"
    )
    async def test_permanent_error_increments_counter(self, mock_generate) -> None:
        mock_generate.side_effect = Exception("model not found")
        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="test")],
            user_query="test",
            llm=AsyncMock(),
        )
        await processor.process(context)
        assert _get_failures() == 1

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.guard.generate_structured_summary"
    )
    async def test_timeout_error_tracked_as_timeout(self, mock_generate) -> None:
        mock_generate.side_effect = Exception("request timeout")
        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="test")],
            user_query="test",
            llm=AsyncMock(),
        )
        await processor.process(context)
        assert _get_failures() == 1


class TestSummarizeProcessorSummarizerLLM:
    """Cover dedicated summarizer_llm invocation over primary llm."""

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor._guarded_summarize"
    )
    async def test_uses_summarizer_llm_when_provided(self, mock_guarded) -> None:
        primary_llm = AsyncMock()
        aux_compactor_llm = AsyncMock()
        summary = StructuredSummary(user_goal="compaction goal")
        mock_guarded.return_value = ([HumanMessage(content="s")], summary)

        processor = SummarizeProcessor()
        context = ProcessorContext(
            messages=[HumanMessage(content="long conversation turn")],
            user_query="query",
            llm=primary_llm,
            summarizer_llm=aux_compactor_llm,
        )

        await processor.process(context)
        # Verify _guarded_summarize received aux_compactor_llm instead of primary_llm
        assert mock_guarded.call_args.kwargs.get("llm") is aux_compactor_llm


class TestRecordFallbackCall:
    def test_increments(self) -> None:
        _sp.circuit_breaker._fallback_calls = 0
        _record_fallback_call()
        assert _sp.circuit_breaker._fallback_calls == 1
        _record_fallback_call()
        assert _sp.circuit_breaker._fallback_calls == 2


class TestProcessorName:
    def test_name_is_summarize(self) -> None:
        assert SummarizeProcessor().name == "summarize"


class TestPreCompactionDeterministicPruneShortCircuit:
    """Cover deterministic pre-compaction tool-result pruning short-circuit."""

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor._guarded_summarize"
    )
    async def test_pre_compaction_prune_bypasses_llm_summarize_when_tokens_reduced_below_ceiling(
        self, mock_guarded
    ) -> None:
        """When deterministic prune brings context below trigger ceiling, bypass LLM summarization completely."""
        cfg = ContextConfig(max_context_tokens=10000)
        processor = SummarizeProcessor(config=cfg)

        large_tool_output = "result_data " * 2000  # ~4000 tokens
        msgs = [
            HumanMessage(content="user request"),
            AIMessage(
                content="thinking...",
                tool_calls=[{"id": "tc1", "name": "grep_tool", "args": {}}],
            ),
            ToolMessage(content=large_tool_output, name="grep_tool", tool_call_id="tc1"),
            AIMessage(
                content="step2...",
                tool_calls=[{"id": "tc2", "name": "web_search", "args": {}}],
            ),
            ToolMessage(content="mid_content", name="web_search", tool_call_id="tc2"),
            AIMessage(
                content="step3...",
                tool_calls=[{"id": "tc3", "name": "bash", "args": {}}],
            ),
            ToolMessage(content="short", name="bash", tool_call_id="tc3"),
        ]

        context = ProcessorContext(
            messages=msgs,
            user_query="test",
            llm=AsyncMock(),
            metadata={
                "enable_pre_compact_tool_prune": True,
                "pre_compact_prune_threshold_tokens": 100,
                "pre_compact_keep_recent_calls": 2,
            },
        )

        result = await processor.process(context)

        # 1. Deterministic prune should have bypassed LLM summarize completely
        mock_guarded.assert_not_called()
        assert result.metadata.get("deterministic_prune_bypassed_summarize") is True
        assert result.tokens_saved > 2000
        # 2. Large tool message should be pruned in-place
        assert "[Tool output pruned: original size" in str(result.messages[2].content)
        # 3. Recent 2 tool messages should remain intact
        assert result.messages[4].content == "mid_content"
        assert result.messages[6].content == "short"

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor._guarded_summarize"
    )
    async def test_pre_compaction_prune_falls_through_to_llm_when_tokens_still_exceed_ceiling(
        self, mock_guarded
    ) -> None:
        """When text messages are still too large after pruning, fall through to guarded LLM summarize."""
        cfg = ContextConfig(max_context_tokens=1000)
        processor = SummarizeProcessor(config=cfg)

        summary = StructuredSummary(user_goal="persisted goal")
        mock_guarded.return_value = ([HumanMessage(content="summarized")], summary)

        # Massive user conversation that cannot be resolved by tool pruning alone
        huge_text = "conversation_context " * 1500
        msgs = [
            HumanMessage(content=huge_text),
            AIMessage(
                content="thinking...",
                tool_calls=[{"id": "tc1", "name": "grep_tool", "args": {}}],
            ),
            ToolMessage(content="short tool output", name="grep_tool", tool_call_id="tc1"),
            AIMessage(content="done"),
        ]

        context = ProcessorContext(
            messages=msgs,
            user_query="test",
            llm=AsyncMock(),
            metadata={
                "enable_pre_compact_tool_prune": True,
                "summarizer_max_context_tokens": 16_000,
            },
        )

        result = await processor.process(context)

        # Still exceeds ceiling -> LLM summarization must be called as fallback
        mock_guarded.assert_called_once()
        assert result.structured_summary is summary

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor._guarded_summarize"
    )
    async def test_pre_compaction_prune_disabled_via_metadata(self, mock_guarded) -> None:
        """When enable_pre_compact_tool_prune=False, proceed directly to LLM summarize without pruning."""
        cfg = ContextConfig(max_context_tokens=10000)
        processor = SummarizeProcessor(config=cfg)

        summary = StructuredSummary(user_goal="persisted goal")
        mock_guarded.return_value = ([HumanMessage(content="summarized")], summary)

        large_tool_output = "result_data " * 2000
        msgs = [
            HumanMessage(content="user request"),
            AIMessage(
                content="thinking...",
                tool_calls=[{"id": "tc1", "name": "grep_tool", "args": {}}],
            ),
            ToolMessage(content=large_tool_output, name="grep_tool", tool_call_id="tc1"),
            AIMessage(content="done"),
        ]

        context = ProcessorContext(
            messages=msgs,
            user_query="test",
            llm=AsyncMock(),
            metadata={"enable_pre_compact_tool_prune": False},
        )

        result = await processor.process(context)

        mock_guarded.assert_called_once()
        assert result.metadata.get("deterministic_prune_bypassed_summarize") is None

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor._guarded_summarize"
    )
    async def test_pre_compaction_prune_with_offload_archives_to_persistent_storage(self, mock_guarded) -> None:
        """When on_prune_offload is provided, pruned tool results are archived with persistent references."""
        offload_mock = AsyncMock(return_value="/vault/archive/tool_output.gz")
        cfg = ContextConfig(max_context_tokens=10000)
        processor = SummarizeProcessor(config=cfg, on_prune_offload=offload_mock)

        large_tool_output = "result_data " * 2000
        msgs = [
            HumanMessage(content="user request"),
            AIMessage(
                content="thinking...",
                tool_calls=[{"id": "tc1", "name": "grep_tool", "args": {}}],
            ),
            ToolMessage(content=large_tool_output, name="grep_tool", tool_call_id="tc1"),
            AIMessage(
                content="step2...",
                tool_calls=[{"id": "tc2", "name": "web_search", "args": {}}],
            ),
            ToolMessage(content="mid_content", name="web_search", tool_call_id="tc2"),
            AIMessage(
                content="step3...",
                tool_calls=[{"id": "tc3", "name": "bash", "args": {}}],
            ),
            ToolMessage(content="short", name="bash", tool_call_id="tc3"),
        ]

        context = ProcessorContext(
            messages=msgs,
            user_query="test",
            llm=AsyncMock(),
            metadata={
                "enable_pre_compact_tool_prune": True,
                "pre_compact_prune_threshold_tokens": 100,
                "pre_compact_keep_recent_calls": 2,
            },
        )

        result = await processor.process(context)

        mock_guarded.assert_not_called()
        offload_mock.assert_called_once()
        assert result.metadata.get("deterministic_prune_bypassed_summarize") is True
        # Tool message content should contain the archive path rendered reference
        assert "/vault/archive/tool_output.gz" in str(result.messages[2].content)
        assert "[Tool result archived" in str(result.messages[2].content)

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor._guarded_summarize"
    )
    async def test_pre_compaction_prune_keep_recent_calls_hard_boundary_min_2(self, mock_guarded) -> None:
        """Even if caller sets pre_compact_keep_recent_calls=0, hard floor ensures last 2 calls are kept."""
        cfg = ContextConfig(max_context_tokens=10000)
        processor = SummarizeProcessor(config=cfg)

        large_1 = "large_one " * 1500
        large_2 = "large_two " * 1500
        large_3 = "large_three " * 1500
        msgs = [
            HumanMessage(content="start"),
            AIMessage(
                content="step1",
                tool_calls=[{"id": "tc1", "name": "grep_tool", "args": {}}],
            ),
            ToolMessage(content=large_1, name="grep_tool", tool_call_id="tc1"),
            AIMessage(
                content="step2",
                tool_calls=[{"id": "tc2", "name": "grep_tool", "args": {}}],
            ),
            ToolMessage(content=large_2, name="grep_tool", tool_call_id="tc2"),
            AIMessage(
                content="step3",
                tool_calls=[{"id": "tc3", "name": "grep_tool", "args": {}}],
            ),
            ToolMessage(content=large_3, name="grep_tool", tool_call_id="tc3"),
        ]

        context = ProcessorContext(
            messages=msgs,
            user_query="test",
            llm=AsyncMock(),
            metadata={
                "enable_pre_compact_tool_prune": True,
                "pre_compact_prune_threshold_tokens": 100,
                # Try setting to 0 to bypass protection
                "pre_compact_keep_recent_calls": 0,
            },
        )

        result = await processor.process(context)

        mock_guarded.assert_not_called()
        # Step 1 should be pruned (head/tail truncated with reason)
        assert "[Tool output pruned: original size" in str(result.messages[2].content)
        assert "summarize_short_circuit" in str(result.messages[2].content)
        # Step 2 and Step 3 must remain intact due to min 2 hard boundary guard
        assert result.messages[4].content == large_2
        assert result.messages[6].content == large_3

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor._guarded_summarize"
    )
    async def test_preflight_fence_bypasses_llm_on_oversized_payload(self, mock_guarded) -> None:
        """When total payload exceeds physical safe watermark, bypass LLM to prevent ContextLengthExceeded."""
        cfg = ContextConfig(max_context_tokens=10000)
        processor = SummarizeProcessor(config=cfg)

        msgs = [HumanMessage(content="overflow " * 3000)]
        context = ProcessorContext(
            messages=msgs,
            user_query="test",
            llm=AsyncMock(),
            metadata={"llm_max_context_tokens": 3000},
        )

        result = await processor.process(context)

        mock_guarded.assert_not_called()
        assert result.metadata.get("summarize_fallback_used") is True


class TestDualWindowAndTurnSafeSlicing:
    """Dual main/summarizer windows, removal of 128K clamp, turn-safe slice_history, and aux budgets."""

    @staticmethod
    def _multi_turn_history_for_target_tokens(
        num_turns: int,
        target_total_tokens: int,
    ) -> list[HumanMessage | AIMessage | ToolMessage]:
        """Build a multi-turn tool-paired conversation calibrated near ``target_total_tokens``."""
        from myrm_agent_harness.utils.token_estimation import estimate_messages_tokens

        per_turn_tokens = max(200, target_total_tokens // num_turns)
        # Calibrate word count from one probe message so ASCII/BPE estimation hits the exact target band.
        sample_unit = "alpha beta gamma delta " * 20
        tokens_per_char = estimate_messages_tokens([HumanMessage(content=sample_unit)]) / len(sample_unit)
        chars_per_half = max(60, int((per_turn_tokens / max(tokens_per_char, 0.1)) * 0.54))
        unit = "alpha beta gamma delta "
        half_text = (unit * (chars_per_half // len(unit) + 1))[:chars_per_half]

        msgs: list[HumanMessage | AIMessage | ToolMessage] = []
        for i in range(num_turns):
            msgs.append(HumanMessage(content=f"turn {i}: {half_text}"))
            msgs.append(
                AIMessage(
                    content=f"plan {i}",
                    tool_calls=[{"id": f"tc_{i}", "name": "read_file", "args": {"path": f"f{i}.py"}}],
                )
            )
            msgs.append(ToolMessage(content=f"out {i}: {half_text}", name="read_file", tool_call_id=f"tc_{i}"))
            msgs.append(AIMessage(content=f"done {i}"))
        return msgs

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor._guarded_summarize"
    )
    async def test_declared_small_window_is_not_inflated_to_128k(self, mock_guarded: AsyncMock) -> None:
        """A declared 32K window must not be silently inflated to 128K."""
        cfg = ContextConfig(max_context_tokens=32_768)
        processor = SummarizeProcessor(config=cfg)
        # Single huge message ~40K tokens (> 32,768 physical window, < 128,000)
        msgs = [HumanMessage(content="x " * 40_000)]
        context = ProcessorContext(
            messages=msgs,
            user_query="test",
            llm=AsyncMock(),
            metadata={"enable_pre_compact_tool_prune": False},
        )

        result = await processor.process(context)

        mock_guarded.assert_not_called()
        assert result.metadata.get("summarize_fallback_used") is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("main_window", "summarizer_window", "num_turns", "load_ratio"),
        [
            (32_768, 32_768, 10, 0.90),  # 32K at 0.90 load
            (65_536, 65_536, 10, 0.92),  # 64K at 0.92 load
            (128_000, 128_000, 10, 0.94),  # 128K at 0.94 load
            (200_000, 128_000, 12, 0.92),  # 200K main + 128K lite
            (1_000_000, 128_000, 16, 0.90),  # 1M main + 128K lite
        ],
    )
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor._guarded_summarize"
    )
    async def test_high_load_and_small_summarizer_use_turn_safe_slice_history(
        self,
        mock_guarded: AsyncMock,
        main_window: int,
        summarizer_window: int,
        num_turns: int,
        load_ratio: float,
    ) -> None:
        """0.85-0.98 load and 1M main + 128K lite enter turn-safe slice_history instead of fallback."""
        from types import SimpleNamespace

        from myrm_agent_harness.utils.token_estimation import estimate_messages_tokens

        cfg = ContextConfig(max_context_tokens=main_window)
        processor = SummarizeProcessor(config=cfg)
        main_llm = SimpleNamespace(max_input_tokens=main_window)
        lite_llm = SimpleNamespace(max_input_tokens=summarizer_window)

        seen_chunks: list[list[object]] = []
        seen_existing: list[StructuredSummary | None] = []

        async def _fake_guarded(**kwargs: object) -> tuple[list[object], StructuredSummary]:
            chunk = list(kwargs["messages"])  # type: ignore[arg-type]
            seen_chunks.append(chunk)
            seen_existing.append(kwargs.get("existing_summary"))  # type: ignore[arg-type]
            return ([HumanMessage(content="s")], StructuredSummary(user_goal=f"chunk-{len(seen_chunks)}"))

        mock_guarded.side_effect = _fake_guarded

        msgs = self._multi_turn_history_for_target_tokens(num_turns, int(main_window * load_ratio))
        # Attach a signed thinking block on the newest assistant turn in the verbatim tail.
        tail_ai = AIMessage(
            content=[
                {"type": "thinking", "thinking": "signed", "signature": "sig-keep"},
                {"type": "text", "text": "latest reply"},
            ]
        )
        msgs.append(tail_ai)
        actual_ratio = estimate_messages_tokens(msgs) / main_window
        assert 0.85 <= actual_ratio <= 0.98, f"expected 0.85..0.98 load, got {actual_ratio:.3f}"

        context = ProcessorContext(
            messages=msgs,
            user_query="test",
            llm=main_llm,  # type: ignore[arg-type]
            summarizer_llm=lite_llm,  # type: ignore[arg-type]
            metadata={
                "enable_pre_compact_tool_prune": False,
                "main_llm_max_context_tokens": main_window,
                "summarizer_max_context_tokens": summarizer_window,
            },
        )

        result = await processor.process(context)

        assert result.metadata.get("summarize_fallback_used") is not True
        assert result.metadata.get("summarize_slice_chunks", 0) >= 1
        assert len(seen_chunks) >= 1
        # Verify every chunk keeps tool_call/ToolMessage pairs intact (no orphan ToolMessage at start).
        for chunk in seen_chunks:
            assert not isinstance(chunk[0], ToolMessage)
            call_ids = {
                tc["id"]
                for m in chunk
                if isinstance(m, AIMessage) and m.tool_calls
                for tc in m.tool_calls
            }
            tool_ids = {m.tool_call_id for m in chunk if isinstance(m, ToolMessage)}
            assert tool_ids <= call_ids
        # Multi-chunk runs chain existing_summary incrementally.
        if len(seen_chunks) > 1:
            assert seen_existing[0] is None
            assert all(item is not None for item in seen_existing[1:])
        # Verbatim tail with signed thinking block survives untouched.
        assert tail_ai in result.messages

    @pytest.mark.asyncio
    @patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor._guarded_summarize"
    )
    async def test_run_scoped_clamp_tightens_summarize_window(self, mock_guarded: AsyncMock) -> None:
        from types import SimpleNamespace

        from myrm_agent_harness.agent.context_management.infra.runtime_window_clamp import (
            RUNTIME_CLAMPED_WINDOWS_KEY,
            resolve_llm_route_key,
        )

        llm = SimpleNamespace(model="gw-model", api_base="https://gw.example/v1", max_input_tokens=200_000)
        cfg = ContextConfig(max_context_tokens=200_000)
        processor = SummarizeProcessor(config=cfg)
        # Single indivisible ~6K message; clamped route window is 4K -> must trip fence and fallback
        msgs = [HumanMessage(content="x " * 6_000)]
        context = ProcessorContext(
            messages=msgs,
            user_query="test",
            llm=llm,  # type: ignore[arg-type]
            summarizer_llm=llm,  # type: ignore[arg-type]
            merged_context={RUNTIME_CLAMPED_WINDOWS_KEY: {resolve_llm_route_key(llm): 4_000}},
            metadata={"enable_pre_compact_tool_prune": False},
        )

        result = await processor.process(context)

        mock_guarded.assert_not_called()
        assert result.metadata.get("summarize_fallback_used") is True


def test_auxiliary_consumers_bound_input_to_narrow_lite_windows() -> None:
    """Session Notes, Memory Extraction, and Archive Summary respect narrow lite LLM windows."""
    from types import SimpleNamespace

    from myrm_agent_harness.agent._internals.context_budget import resolve_extraction_max_input_chars
    from myrm_agent_harness.agent.context_management.archive_checkpoint.summary_service import (
        _resolve_archive_max_input_chars,
    )
    from myrm_agent_harness.agent.context_management.strategies.session_notes.updater import (
        _resolve_update_token_budget,
        _truncate_messages_for_update,
    )

    lite_16k = SimpleNamespace(max_input_tokens=16_384)
    lite_128k = SimpleNamespace(max_input_tokens=128_000)

    # 1. Memory extraction budget shrinks on 16K and keeps 80K default on 128K
    assert resolve_extraction_max_input_chars(lite_16k) < 20_000  # type: ignore[arg-type]
    assert resolve_extraction_max_input_chars(lite_128k) == 80_000  # type: ignore[arg-type]

    # 2. Archive summary budget shrinks on 16K and keeps 30K default on 128K
    assert _resolve_archive_max_input_chars(lite_16k, 30_000) < 22_000  # type: ignore[arg-type]
    assert _resolve_archive_max_input_chars(lite_128k, 30_000) == 30_000  # type: ignore[arg-type]

    # 3. Session Notes token budget trims old messages on 16K
    budget = _resolve_update_token_budget(lite_16k, existing_notes_tokens=1_000)  # type: ignore[arg-type]
    assert budget is not None and 512 <= budget < 10_000
    huge_msgs = [HumanMessage(content="word " * 4_000) for _ in range(5)]
    trimmed = _truncate_messages_for_update(huge_msgs, 120_000, max_tokens=budget)
    assert len(trimmed) < len(huge_msgs)


@pytest.mark.asyncio
async def test_sliced_summarize_preserves_chunk_fidelity_protected_blocks_and_dropped_manifest() -> None:
    """Chunked summarization must not bloat-cap intermediate chunks or drop middle-turn preservation blocks."""
    from types import SimpleNamespace

    from langchain_core.messages import BaseMessage

    from myrm_agent_harness.agent.context_management.eviction_marks.marks import EvictionMark, with_message_marks
    from myrm_agent_harness.agent.context_management.strategies.summary.summarizer import summary as summary_mod

    main_llm = SimpleNamespace(max_input_tokens=1_000_000)
    lite_llm = SimpleNamespace(max_input_tokens=128_000)
    filler = "x " * 12_000
    msgs: list[BaseMessage] = [
        SystemMessage(content="You are an architect."),
        HumanMessage(content="Start task."),
        AIMessage(content="Ready."),
        HumanMessage(
            content=(
                "Turn 2 constraint: You must NEVER drop production tables! "
                "<preserve_context>SECRET_POLICY_999</preserve_context> " + filler
            )
        ),
        AIMessage(content="Investigated commit cafebabe9876543210 in /app/payments/ledger.py " + filler),
        with_message_marks(HumanMessage(content="IMMUNE_RULE_777: always verify idempotency key"), EvictionMark.PINNED),
    ]
    for i in range(3, 25):
        if i == 15:
            msgs.append(HumanMessage(content=f"Turn {i}: verify commit cafebabe9876543210 in app/payments/ledger.py " + filler))
        else:
            msgs.append(HumanMessage(content=f"Turn {i}: work {i} " + filler))
        msgs.append(AIMessage(content=f"Turn {i}: done {i} " + filler))
    msgs.append(HumanMessage(content="Final turn"))
    msgs.append(AIMessage(content="Finishing"))

    seen_existing: list[StructuredSummary] = []

    def _rich_summary() -> StructuredSummary:
        return StructuredSummary(
            user_goal="G" * 260,
            completed_actions=[f"action_{i}" for i in range(6)],
            key_findings=[f"finding_{i}" for i in range(4)],
            constraints_and_preferences=[f"constraint_{i}" for i in range(4)],
        )

    async def _fake_full(*args: object, **kwargs: object) -> StructuredSummary:
        return _rich_summary()

    async def _fake_inc(*args: object, **kwargs: object) -> StructuredSummary:
        prev = args[1]
        assert isinstance(prev, StructuredSummary)
        seen_existing.append(prev)
        return _rich_summary()

    with (
        patch.object(summary_mod, "_summarize_full_with_audit", side_effect=_fake_full),
        patch.object(summary_mod, "_summarize_incremental_with_audit", side_effect=_fake_inc),
    ):
        proc = SummarizeProcessor(config=ContextConfig(max_context_tokens=1_000_000, tail_budget_ratio=0.20))
        ctx = ProcessorContext(
            messages=list(msgs),
            user_query="",
            chat_id="chat-sliced-fidelity",
            llm=main_llm,  # type: ignore[arg-type]
            summarizer_llm=lite_llm,  # type: ignore[arg-type]
            metadata={
                "main_llm_max_context_tokens": 1_000_000,
                "summarizer_max_context_tokens": 128_000,
                "enable_pre_compact_tool_prune": False,
            },
        )
        result = await proc.process(ctx)

    # Intermediate chunk summaries must never be crushed by per-chunk bloat capping.
    assert len(seen_existing) >= 1
    first_passed = seen_existing[0]
    assert len(first_passed.user_goal) == 260
    assert len(first_passed.completed_actions) == 6
    assert len(first_passed.key_findings) == 4
    assert len(first_passed.constraints_and_preferences) == 4

    # Full-history finalization must retain middle-turn preserved context, immune rules, anchors, and dropped manifest.
    joined = "\n".join(str(m.content) for m in result.messages)
    assert "SECRET_POLICY_999" in joined
    assert "IMMUNE_RULE_777" in joined
    assert "cafebabe9876543210" in joined
    assert result.structured_summary is not None
    assert any("NEVER drop production tables" in item for item in result.structured_summary.dropped_manifest)


def test_preflight_watermark_aligned_with_downstream_aux_guard_across_windows() -> None:
    """Unified preflight and slice budgets must never exceed _guard_aux_context across 16K..1M windows."""
    from types import SimpleNamespace

    from langchain_core.messages import BaseMessage

    from myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.slicing import (
        evaluate_summarize_preflight,
    )
    from myrm_agent_harness.agent.context_management.strategies.summary.summarizer.guard import (
        _AUX_CONTEXT_SAFETY_RATIO,
        _AUX_PROMPT_OVERHEAD,
    )
    from myrm_agent_harness.utils.token_estimation import estimate_messages_tokens

    # 1. Single-shot 815K payload on a 1M summarizer must trigger slicing (above 0.80 aux guard ceiling).
    llm_1m = SimpleNamespace(max_input_tokens=1_000_000)
    cfg_1m = ContextConfig(max_context_tokens=1_000_000)
    msgs_1m = [HumanMessage(content="turn " + "w " * 200) for _ in range(10)]
    ctx_1m = ProcessorContext(
        messages=msgs_1m,
        user_query="",
        llm=llm_1m,  # type: ignore[arg-type]
        summarizer_llm=llm_1m,  # type: ignore[arg-type]
        metadata={"main_llm_max_context_tokens": 1_000_000, "summarizer_max_context_tokens": 1_000_000},
    )
    verdict_1m, plan_1m = evaluate_summarize_preflight(ctx_1m, cfg_1m, llm_1m, messages_tokens=815_000)  # type: ignore[arg-type]
    assert verdict_1m.is_safe is False
    assert verdict_1m.action_recommended == "slice_history"
    assert verdict_1m.safe_input_budget <= int(1_000_000 * _AUX_CONTEXT_SAFETY_RATIO) - _AUX_PROMPT_OVERHEAD
    assert plan_1m is not None

    # 2. Multi-chunk slice budgets across 16K..1M stay safely below downstream incremental _guard_aux_context.
    for aux_window in (16_384, 32_768, 128_000, 500_000, 1_000_000):
        aux_llm = SimpleNamespace(max_input_tokens=aux_window)
        cfg = ContextConfig(max_context_tokens=max(aux_window, 128_000))
        ctx = ProcessorContext(
            messages=msgs_1m,
            user_query="",
            llm=aux_llm,  # type: ignore[arg-type]
            summarizer_llm=aux_llm,  # type: ignore[arg-type]
            metadata={
                "main_llm_max_context_tokens": max(aux_window, 1_000_000),
                "summarizer_max_context_tokens": aux_window,
            },
        )
        verdict, _ = evaluate_summarize_preflight(
            ctx,
            cfg,
            aux_llm,  # type: ignore[arg-type]
            messages_tokens=int(aux_window * 0.92),
        )
        guard_ceiling = int(aux_window * _AUX_CONTEXT_SAFETY_RATIO) - _AUX_PROMPT_OVERHEAD
        assert verdict.safe_input_budget <= guard_ceiling

    # 3. End-to-end multi-chunk packing on narrow 16K/32K windows leaves >= 5,000 prompt-token headroom.
    for aux_window in (16_384, 32_768):
        aux_llm = SimpleNamespace(max_input_tokens=aux_window)
        cfg = ContextConfig(max_context_tokens=128_000, tail_budget_ratio=0.10)
        msgs: list[BaseMessage] = []
        for idx in range(14):
            msgs.append(HumanMessage(content=f"Turn {idx} " + "a " * 1_500))
            msgs.append(AIMessage(content=f"Reply {idx} " + "b " * 1_500))
        ctx = ProcessorContext(
            messages=msgs,
            user_query="",
            llm=aux_llm,  # type: ignore[arg-type]
            summarizer_llm=aux_llm,  # type: ignore[arg-type]
            metadata={
                "main_llm_max_context_tokens": 128_000,
                "summarizer_max_context_tokens": aux_window,
            },
        )
        verdict, plan = evaluate_summarize_preflight(
            ctx,
            cfg,
            aux_llm,  # type: ignore[arg-type]
            messages_tokens=estimate_messages_tokens(msgs),
        )
        assert plan is not None and len(plan.chunks) > 1
        incremental_guard_ceiling = int(aux_window * _AUX_CONTEXT_SAFETY_RATIO) - 5_000
        for chunk in plan.chunks:
            assert estimate_messages_tokens(chunk) <= incremental_guard_ceiling


@pytest.mark.asyncio
async def test_standalone_summarize_isolates_unknown_summarizer_and_honors_clamped_tail_budget() -> None:
    """Standalone SummarizeProcessor isolates distinct unknown summarizers and scales tail_budget after runtime clamp."""
    from types import SimpleNamespace

    from myrm_agent_harness.agent.context_management.infra.runtime_window_clamp import (
        RUNTIME_CLAMPED_WINDOWS_KEY,
        resolve_llm_route_key,
    )
    from myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.apply import (
        assemble_summarized_messages,
    )
    from myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.slicing import (
        evaluate_summarize_preflight,
        resolve_effective_main_config,
        resolve_summarizer_context_window,
    )
    from myrm_agent_harness.core.config.model_identity import DEFAULT_MAX_CONTEXT_TOKENS
    from myrm_agent_harness.utils.token_estimation import estimate_messages_tokens

    main_llm = SimpleNamespace(model="gw/big-1m", api_base="https://gw.example/v1", max_input_tokens=1_000_000)
    unknown_summarizer = SimpleNamespace(model="local/unknown-small", api_base="http://127.0.0.1:11434")
    cfg = ContextConfig(max_context_tokens=1_000_000, tail_budget_ratio=0.20)

    # 1. Distinct unknown summarizer must never inherit main's 1M window via config or llm_max_context_tokens.
    ctx_separate = ProcessorContext(
        messages=[HumanMessage(content="hello")],
        user_query="",
        llm=main_llm,  # type: ignore[arg-type]
        summarizer_llm=unknown_summarizer,  # type: ignore[arg-type]
        metadata={"llm_max_context_tokens": 1_000_000, "main_llm_max_context_tokens": 1_000_000},
    )
    assert resolve_summarizer_context_window(ctx_separate, cfg, unknown_summarizer) == DEFAULT_MAX_CONTEXT_TOKENS  # type: ignore[arg-type]

    # 2. Runtime-clamped standalone run scales tail_budget and effective config to the clamped window (not 1M).
    clamped_window = 65_536
    merged_clamped = {RUNTIME_CLAMPED_WINDOWS_KEY: {resolve_llm_route_key(main_llm): clamped_window}}
    turns = [
        HumanMessage(content=f"Turn {i} " + "word " * 2_000)
        for i in range(30)
    ]
    ctx_unclamped = ProcessorContext(
        messages=list(turns),
        user_query="",
        chat_id="standalone-unclamped",
        llm=main_llm,  # type: ignore[arg-type]
        summarizer_llm=main_llm,  # type: ignore[arg-type]
        metadata={"enable_pre_compact_tool_prune": False},
    )
    ctx_clamped = ProcessorContext(
        messages=list(turns),
        user_query="",
        chat_id="standalone-clamp",
        llm=main_llm,  # type: ignore[arg-type]
        summarizer_llm=main_llm,  # type: ignore[arg-type]
        merged_context=merged_clamped,
        metadata={"enable_pre_compact_tool_prune": False},
    )
    eff_cfg = resolve_effective_main_config(ctx_clamped, cfg)
    assert eff_cfg.max_context_tokens == clamped_window

    # evaluate_summarize_preflight passes clamped main_max_ctx into plan_turn_safe_slices so tail excludes only ~13K.
    verdict, plan = evaluate_summarize_preflight(
        ctx_clamped,
        cfg,
        main_llm,  # type: ignore[arg-type]
        messages_tokens=estimate_messages_tokens(turns),
    )
    assert verdict.is_safe is False and plan is not None
    planned_count = sum(len(chunk) for chunk in plan.chunks)
    assert planned_count < len(turns) and planned_count >= len(turns) // 2

    # assemble_summarized_messages trims tail to ~20% of 65K instead of keeping all ~60K under 1M's 200K budget.
    unclamped_tokens = assemble_summarized_messages(ctx_unclamped, StructuredSummary(user_goal="summary"), cfg)
    clamped_tokens = assemble_summarized_messages(ctx_clamped, StructuredSummary(user_goal="summary"), cfg)
    assert clamped_tokens < unclamped_tokens // 2
    assert len(ctx_clamped.messages) < len(ctx_unclamped.messages)

    # Single-shot SummarizeProcessor.process forwards clamped config to _guarded_summarize.
    captured_cfg: list[ContextConfig] = []

    async def _fake_guarded(**kwargs: object) -> tuple[list[object], StructuredSummary]:
        captured_cfg.append(kwargs["config"])  # type: ignore[arg-type]
        return ([HumanMessage(content="s")], StructuredSummary(user_goal="ok"))

    ctx_single = ProcessorContext(
        messages=[HumanMessage(content="short history")],
        user_query="",
        llm=main_llm,  # type: ignore[arg-type]
        summarizer_llm=main_llm,  # type: ignore[arg-type]
        merged_context=merged_clamped,
        metadata={"enable_pre_compact_tool_prune": False},
    )
    with patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor.processor._guarded_summarize",
        side_effect=_fake_guarded,
    ):
        await SummarizeProcessor(config=cfg).process(ctx_single)
    assert len(captured_cfg) == 1
    assert captured_cfg[0].max_context_tokens == clamped_window
