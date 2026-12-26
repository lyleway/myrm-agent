"""stream_recovery.py 的 overflow / failover / safety refusal / steering / subagent 测试。

覆盖 stream_recovery.py 中 _handle_overflow、_handle_failover、
_handle_safety_refusal_fallback、_handle_steering、_handle_subagent_notifications 等方法。
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import Command

from myrm_agent_harness.agent.streaming.stream_executor import (
    StreamContext,
    StreamExecutor,
)
from myrm_agent_harness.agent.streaming.types import AgentEventType
from myrm_agent_harness.agent.types import AgentRunStatistics
from tests.support.provider_errors import provider_error


class FakeCompactor:
    def __init__(self) -> None:
        self.events: list[object] = []

    async def put(self, event: object) -> None:
        self.events.append(event)

    async def flush(self) -> None:
        pass


@pytest.fixture
def ctx():
    stats = AgentRunStatistics()
    return StreamContext(
        agent=MagicMock(),
        agent_input={"messages": [HumanMessage(content="test")]},
        merged_context={"locale": "en"},
        run_config={},
        stats=stats,
        message_id="recovery_test",
        cancel_token=None,
        steering_token=None,
        source_tracker=MagicMock(),
        output_queue=asyncio.Queue(),
    )


def _make_executor(ctx: StreamContext) -> StreamExecutor:
    executor = StreamExecutor(
        ctx=ctx,
        fallback_llm=None,
        safety_fallback_llm=None,
        rebuild_agent_fn=MagicMock(),
    )
    executor._compactor = FakeCompactor()
    return executor


# ─── _handle_overflow ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_overflow_not_overflow_error(ctx):
    """Non-overflow errors are not handled."""
    executor = _make_executor(ctx)
    exc = RuntimeError("not overflow")

    with patch(
        "myrm_agent_harness.agent.streaming.recovery.stream_recovery.is_context_overflow",
        return_value=False,
    ):
        result = await executor._handle_overflow(exc, 0)

    assert result is False


@pytest.mark.asyncio
async def test_overflow_retries_exhausted(ctx):
    """When retries >= MAX, marks compression_exhausted."""
    executor = _make_executor(ctx)
    exc = RuntimeError("context length exceeded")

    with patch(
        "myrm_agent_harness.agent.streaming.recovery.stream_recovery.is_context_overflow",
        return_value=True,
    ):
        result = await executor._handle_overflow(exc, 2)

    assert result is False
    assert ctx.stats.compression_exhausted is True


@pytest.mark.asyncio
async def test_overflow_stage1_structured_summary_success(ctx):
    """Tier 1 (retries=0): calls generate_structured_summary when llm is present."""
    from langchain_core.messages import HumanMessage

    from myrm_agent_harness.agent.context_management.infra.schemas import StructuredSummary

    ctx.llm = MagicMock()
    ctx.agent_input = {"messages": [HumanMessage(content="A" * 1000)]}
    executor = _make_executor(ctx)
    exc = RuntimeError("context length exceeded")

    mock_summary = StructuredSummary(user_goal="Test Goal")
    compacted_msgs = [HumanMessage(content="Compacted short")]

    with (
        patch(
            "myrm_agent_harness.agent.streaming.recovery.stream_recovery.is_context_overflow",
            return_value=True,
        ),
        patch(
            "myrm_agent_harness.agent.context_management.strategies.summary.summarizer.generate_structured_summary",
            new_callable=AsyncMock,
            return_value=(compacted_msgs, mock_summary),
        ) as summary_mock,
    ):
        result = await executor._handle_overflow(exc, 0)

    assert result is True
    summary_mock.assert_called_once()
    assert ctx.agent_input["messages"] == compacted_msgs
    events = executor._compactor.events
    status_events = [e for e in events if isinstance(e, dict) and e.get("step_key") == "context_compaction"]
    assert len(status_events) == 1
    assert status_events[0]["restart"] is True


@pytest.mark.asyncio
async def test_overflow_stage1_compact(ctx):
    """Tier 2 fallback: calls _emergency_compact when Tier 1 is skipped/yields 0."""
    executor = _make_executor(ctx)
    exc = RuntimeError("context length exceeded")

    with (
        patch(
            "myrm_agent_harness.agent.streaming.recovery.stream_recovery.is_context_overflow",
            return_value=True,
        ),
        patch(
            "myrm_agent_harness.agent.streaming.recovery.stream_recovery._emergency_compact",
            new_callable=AsyncMock,
            return_value=500,
        ) as compact_mock,
    ):
        result = await executor._handle_overflow(exc, 0)

    assert result is True
    compact_mock.assert_called_once()
    events = executor._compactor.events
    status_events = [e for e in events if isinstance(e, dict) and e.get("step_key") == "context_compaction"]
    assert len(status_events) == 1
    assert status_events[0]["restart"] is True


@pytest.mark.asyncio
async def test_overflow_stage1_fallthrough_to_truncate(ctx):
    """Stage 1 with saved=0 falls through to truncation."""
    executor = _make_executor(ctx)
    exc = RuntimeError("context length exceeded")

    with (
        patch(
            "myrm_agent_harness.agent.streaming.recovery.stream_recovery.is_context_overflow",
            return_value=True,
        ),
        patch(
            "myrm_agent_harness.agent.streaming.recovery.stream_recovery._emergency_compact",
            new_callable=AsyncMock,
            return_value=0,
        ),
        patch(
            "myrm_agent_harness.agent.streaming.recovery.stream_recovery._truncate_oldest_rounds",
            return_value=200,
        ) as truncate_mock,
    ):
        result = await executor._handle_overflow(exc, 0)

    assert result is True
    truncate_mock.assert_called_once()
    events = executor._compactor.events
    status_events = [e for e in events if isinstance(e, dict) and e.get("step_key") == "context_truncation"]
    assert len(status_events) == 1
    assert status_events[0]["restart"] is True


@pytest.mark.asyncio
async def test_overflow_resume_mode_rejected(ctx):
    """Resume mode (Command) cannot be compacted."""
    ctx.agent_input = Command(resume="some_value")
    executor = _make_executor(ctx)
    exc = RuntimeError("context length exceeded")

    with patch(
        "myrm_agent_harness.agent.streaming.recovery.stream_recovery.is_context_overflow",
        return_value=True,
    ):
        result = await executor._handle_overflow(exc, 0)

    assert result is False


@pytest.mark.asyncio
async def test_overflow_zero_progress_fails_fast_and_emits_terminal_event(ctx):
    """When Tier 1/2/3 free 0 tokens, _handle_overflow must stop immediately instead of blind retry."""
    executor = _make_executor(ctx)
    exc = RuntimeError("maximum context length is 32768 tokens")

    with (
        patch(
            "myrm_agent_harness.agent.streaming.recovery.stream_recovery.is_context_overflow",
            return_value=True,
        ),
        patch(
            "myrm_agent_harness.agent.streaming.recovery.stream_recovery._emergency_compact",
            new_callable=AsyncMock,
            return_value=0,
        ),
        patch(
            "myrm_agent_harness.agent.streaming.recovery.stream_recovery._truncate_oldest_rounds",
            return_value=0,
        ),
    ):
        result = await executor._handle_overflow(exc, 0)

    assert result is False
    assert ctx.stats.compression_exhausted is True
    exhausted = [e for e in executor._compactor.events if isinstance(e, dict) and e.get("step_key") == "context_overflow_exhausted"]
    assert len(exhausted) == 1
    assert exhausted[0]["restart"] is False
    assert exhausted[0]["terminal_code"] == "context_overflow_after_compaction"


@pytest.mark.asyncio
async def test_overflow_records_run_scoped_clamp_without_mutating_shared_llm_or_other_routes(ctx):
    """Explicit total-window 400 clamps only this run's active route and never mutates the shared LLM."""
    from types import SimpleNamespace

    from myrm_agent_harness.agent.context_management.infra.runtime_window_clamp import (
        get_runtime_clamped_window,
    )
    from myrm_agent_harness.agent.streaming.recovery.context_pressure_gate import resolve_effective_config

    shared_primary = SimpleNamespace(model="gw/big", api_base="https://gw-a.example/v1", max_input_tokens=1_000_000)
    backup_llm = SimpleNamespace(model="gw/backup", api_base="https://gw-b.example/v1", max_input_tokens=1_000_000)
    ctx.llm = shared_primary  # type: ignore[assignment]
    ctx.merged_context = {"locale": "en", "max_context_tokens": 1_000_000}
    executor = _make_executor(ctx)
    exc = provider_error(
        "openai",
        400,
        {"error": {"message": "This model's maximum context length is 65536 tokens. Your prompt had 90000 tokens."}},
    )

    with (
        patch(
            "myrm_agent_harness.agent.streaming.recovery.stream_recovery._emergency_compact",
            new_callable=AsyncMock,
            return_value=1200,
        ),
        patch(
            "myrm_agent_harness.agent.context_management.strategies.summary.summarizer.generate_structured_summary",
            new_callable=AsyncMock,
            side_effect=RuntimeError("skip tier1"),
        ),
    ):
        result = await executor._handle_overflow(exc, 0)

    assert result is True
    # Shared LLM instance is untouched
    assert shared_primary.max_input_tokens == 1_000_000
    # Active run's primary route is clamped to 65,536
    assert get_runtime_clamped_window(ctx.merged_context, shared_primary) == 65_536
    assert resolve_effective_config(ctx.merged_context, shared_primary).max_context_tokens == 65_536
    # A concurrent run with fresh merged_context is unaffected
    assert resolve_effective_config({"max_context_tokens": 1_000_000}, shared_primary).max_context_tokens == 1_000_000
    # A fallback model on a different route is unaffected
    assert resolve_effective_config(ctx.merged_context, backup_llm).max_context_tokens == 1_000_000


@pytest.mark.asyncio
async def test_overflow_tier1_forwards_clamped_window_and_aux_guard_trims_before_call(ctx):
    """Tier 1 overflow summary must pass clamped window into _guard_aux_context so it trims before calling LLM."""
    from types import SimpleNamespace

    from myrm_agent_harness.agent.context_management.strategies.summary.summarizer.guard import _guard_aux_context
    from myrm_agent_harness.utils.token_estimation import estimate_messages_tokens

    shared_primary = SimpleNamespace(model="openai/gpt-4o", api_base="https://api.openai.com/v1", max_input_tokens=200_000)
    ctx.llm = shared_primary  # type: ignore[assignment]
    ctx.agent_input = {"messages": [HumanMessage(content="long conversation " * 200)]}
    ctx.merged_context = {"locale": "en", "max_context_tokens": 200_000}
    executor = _make_executor(ctx)
    exc = provider_error(
        "openai",
        400,
        {"error": {"message": "This model's maximum context length is 32768 tokens. However, you requested 80000 tokens."}},
    )

    captured_kwargs: dict[str, object] = {}

    async def _fake_summary(**kwargs: object) -> tuple[list[object], object]:
        captured_kwargs.update(kwargs)
        return [HumanMessage(content="short")], SimpleNamespace()

    with patch(
        "myrm_agent_harness.agent.context_management.strategies.summary.summarizer.generate_structured_summary",
        side_effect=_fake_summary,
    ):
        result = await executor._handle_overflow(exc, 0)

    assert result is True
    assert captured_kwargs.get("summarizer_max_context_tokens") == 32_768

    # Verify _guard_aux_context honors max_context_override even when unmutated LLM still reports 200K.
    msgs_80k = [HumanMessage(content="word " * 10_000) for _ in range(8)]
    trimmed = _guard_aux_context(msgs_80k, shared_primary, prompt_tokens=2_000, max_context_override=32_768)  # type: ignore[arg-type]
    assert len(trimmed) < len(msgs_80k)
    assert estimate_messages_tokens(trimmed) <= int(32_768 * 0.8) - 2_000


def test_ui_budget_window_and_privacy_routing_respect_runtime_clamps():
    """UI budget snapshot reflects active runtime clamp, and PrivacyRouting isolates local vs cloud clamp keys."""
    from langchain_core.language_models import BaseChatModel
    from langchain_core.outputs import ChatGeneration, ChatResult

    from myrm_agent_harness.agent._internals.context_budget import resolve_budget_window_for_runtime
    from myrm_agent_harness.agent.context_management.infra.runtime_window_clamp import (
        apply_runtime_window_clamp,
        record_runtime_clamped_window,
        resolve_llm_route_key,
    )
    from myrm_agent_harness.core.config.model_identity import ModelIdentity, ResolvedModelMetadata
    from myrm_agent_harness.core.security.guards.privacy_tracker import (
        get_privacy_tracker,
        reset_privacy_tracker,
    )
    from myrm_agent_harness.core.security.types import SensitivityLevel
    from myrm_agent_harness.toolkits.llms.routing.privacy_routing import PrivacyRoutingModel

    class _Leaf(BaseChatModel):
        model: str
        api_base: str
        resolved_metadata: ResolvedModelMetadata | None = None

        @property
        def _llm_type(self) -> str:
            return "leaf"

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="ok"))])

    cloud = _Leaf(
        model="anthropic/claude-sonnet-4",
        api_base="https://api.anthropic.com",
        resolved_metadata=ResolvedModelMetadata(
            identity=ModelIdentity.from_provider_model("anthropic", "claude-sonnet-4"),
            max_context_tokens=200_000,
            window_source="declared",
        ),
    )
    local = _Leaf(
        model="ollama/qwen3:8b",
        api_base="http://localhost:11434",
        resolved_metadata=ResolvedModelMetadata(
            identity=ModelIdentity.from_provider_model("ollama", "qwen3:8b"),
            max_context_tokens=8_192,
            window_source="declared",
        ),
    )
    router = PrivacyRoutingModel(cloud_llm=cloud, local_llm=local)

    # 1. UI budget window follows active run-scoped clamp (both known and unknown initial window).
    merged_known: dict[str, object] = {"max_context_tokens": 200_000, "window_source": "declared"}
    record_runtime_clamped_window(merged_known, cloud, ValueError("This model's maximum context length is 65536 tokens."))
    assert resolve_budget_window_for_runtime(merged_known, cloud) == (65_536, "declared")

    merged_unknown: dict[str, object] = {"window_source": "unknown"}
    record_runtime_clamped_window(merged_unknown, cloud, ValueError("This model's maximum context length is 32768 tokens."))
    assert resolve_budget_window_for_runtime(merged_unknown, cloud) == (32_768, "declared")

    # 2. PrivacyRouting resolves local route key on S3 turns so local overflow never clamps cloud route.
    reset_privacy_tracker()
    tracker = get_privacy_tracker()
    try:
        tracker.escalate(SensitivityLevel.S3, "user_input")
        assert resolve_llm_route_key(router) == resolve_llm_route_key(local)
        merged_pr: dict[str, object] = {}
        assert record_runtime_clamped_window(
            merged_pr, router, ValueError("This model's maximum context length is 4096 tokens.")
        ) == 4_096
        assert apply_runtime_window_clamp(8_192, merged_pr, local) == 4_096
        assert apply_runtime_window_clamp(200_000, merged_pr, cloud) == 200_000

        tracker.reset_turn()
        assert resolve_llm_route_key(router) == resolve_llm_route_key(cloud)
        assert apply_runtime_window_clamp(200_000, merged_pr, router) == 200_000
    finally:
        reset_privacy_tracker()


# ─── _handle_failover ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_failover_no_fallback(ctx):
    """No fallback LLM → failover not triggered."""
    executor = _make_executor(ctx)
    exc = RuntimeError("model error")

    from myrm_agent_harness.toolkits.llms.errors.classifier import ErrorKind

    with patch(
        "myrm_agent_harness.agent.streaming.recovery.stream_recovery.classify_error",
        return_value=ErrorKind.RATE_LIMIT,
    ):
        result = await executor._handle_failover(exc)

    assert result is False


@pytest.mark.asyncio
async def test_failover_unconfigured_emits_status(ctx):
    """Failoverable error without fallback LLM emits unconfigured STATUS once."""
    executor = _make_executor(ctx)

    from myrm_agent_harness.toolkits.llms.errors.classifier import ErrorKind

    with patch(
        "myrm_agent_harness.agent.streaming.recovery.stream_recovery.classify_error",
        return_value=ErrorKind.MODEL_NOT_FOUND,
    ):
        result = await executor._handle_failover(RuntimeError("no tool use"))

    assert result is False
    events = executor._compactor.events
    unconfigured = [e for e in events if isinstance(e, dict) and e.get("step_key") == "model_failover_unconfigured"]
    assert len(unconfigured) == 1
    assert unconfigured[0]["error_kind"] == ErrorKind.MODEL_NOT_FOUND.value
    # Unconfigured is a hint only — the turn does NOT restart, so no restart flag.
    assert "restart" not in unconfigured[0]

    with patch(
        "myrm_agent_harness.agent.streaming.recovery.stream_recovery.classify_error",
        return_value=ErrorKind.MODEL_NOT_FOUND,
    ):
        result2 = await executor._handle_failover(RuntimeError("no tool use again"))

    assert result2 is False
    unconfigured2 = [
        e
        for e in executor._compactor.events
        if isinstance(e, dict) and e.get("step_key") == "model_failover_unconfigured"
    ]
    assert len(unconfigured2) == 1


@pytest.mark.asyncio
async def test_failover_quota_exhausted_unconfigured_emits_status(ctx):
    """Quota exhausted error (even if classified as RATE_LIMIT) emits model_failover_unconfigured."""
    executor = _make_executor(ctx)

    from myrm_agent_harness.toolkits.llms.errors.classifier import ErrorKind

    # Classified as RATE_LIMIT, but error message has quota exhausted signature
    with patch(
        "myrm_agent_harness.agent.streaming.recovery.stream_recovery.classify_error",
        return_value=ErrorKind.RATE_LIMIT,
    ):
        result = await executor._handle_failover(
            RuntimeError("429 insufficient_quota: You exceeded your current quota")
        )

    assert result is False
    events = executor._compactor.events
    unconfigured = [e for e in events if isinstance(e, dict) and e.get("step_key") == "model_failover_unconfigured"]
    assert len(unconfigured) == 1
    assert unconfigured[0]["error_kind"] == ErrorKind.RATE_LIMIT.value


@pytest.mark.asyncio
async def test_safety_fallback_unconfigured_emits_status(ctx):
    """Safety block without safety_fallback_llm emits safety_fallback_unconfigured STATUS."""
    executor = _make_executor(ctx)

    from myrm_agent_harness.toolkits.llms.errors.classifier import ErrorKind

    with patch(
        "myrm_agent_harness.agent.streaming.recovery.stream_recovery.classify_error",
        return_value=ErrorKind.SAFETY_BLOCK,
    ):
        result = await executor._handle_failover(RuntimeError("content blocked"))

    assert result is False
    events = executor._compactor.events
    assert any(isinstance(e, dict) and e.get("step_key") == "safety_fallback_unconfigured" for e in events)


@pytest.mark.asyncio
async def test_failover_success(ctx):
    """Failover with available fallback LLM succeeds (using TIMEOUT, a non-deferred kind)."""
    fallback_llm = MagicMock()
    fallback_llm.model_name = "gpt-4o-mini"
    rebuild_fn = MagicMock()

    executor = StreamExecutor(
        ctx=ctx,
        fallback_llm=fallback_llm,
        safety_fallback_llm=None,
        rebuild_agent_fn=rebuild_fn,
    )
    executor._compactor = FakeCompactor()

    exc = RuntimeError("model error")

    from myrm_agent_harness.toolkits.llms.errors.classifier import ErrorKind

    with patch(
        "myrm_agent_harness.agent.streaming.recovery.stream_recovery.classify_error",
        return_value=ErrorKind.TIMEOUT,
    ):
        result = await executor._handle_failover(exc)

    assert result is True
    assert executor.failover_used is True
    rebuild_fn.assert_called_once_with(fallback_llm)

    events = executor._compactor.events
    failover_events = [e for e in events if isinstance(e, dict) and e.get("step_key") == "model_failover"]
    assert len(failover_events) == 1
    assert failover_events[0]["fallback_model"] == "gpt-4o-mini"
    assert failover_events[0]["restart"] is True


@pytest.mark.asyncio
async def test_failover_auth_with_fallback(ctx):
    """Primary auth failure with a configured fallback should still failover."""
    fallback_llm = MagicMock()
    fallback_llm.model_name = "MiniMax-M3"
    rebuild_fn = MagicMock()

    executor = StreamExecutor(
        ctx=ctx,
        fallback_llm=fallback_llm,
        safety_fallback_llm=None,
        rebuild_agent_fn=rebuild_fn,
    )
    executor._compactor = FakeCompactor()

    from myrm_agent_harness.toolkits.llms.errors.classifier import ErrorKind

    mock_emitter = AsyncMock()
    with (
        patch(
            "myrm_agent_harness.agent.streaming.recovery.stream_recovery.classify_error",
            return_value=ErrorKind.AUTH,
        ),
        patch(
            "myrm_agent_harness.toolkits.llms.fallback.context.get_active_failover_emitter",
            return_value=mock_emitter,
        ),
    ):
        result = await executor._handle_failover(RuntimeError("401 Unauthorized invalid api key"))

    assert result is True
    assert executor.failover_used is True
    rebuild_fn.assert_called_once_with(fallback_llm)
    events = executor._compactor.events
    failover_events = [e for e in events if isinstance(e, dict) and e.get("step_key") == "model_failover"]
    assert len(failover_events) == 1
    assert failover_events[0]["error_kind"] == ErrorKind.AUTH.value
    assert failover_events[0]["restart"] is True
    mock_emitter.emit_failover.assert_awaited_once()


@pytest.mark.asyncio
async def test_failover_already_used(ctx):
    """Failover cannot be used twice."""
    fallback_llm = MagicMock()
    executor = StreamExecutor(
        ctx=ctx,
        fallback_llm=fallback_llm,
        safety_fallback_llm=None,
        rebuild_agent_fn=MagicMock(),
    )
    executor._compactor = FakeCompactor()
    executor.failover_used = True

    from myrm_agent_harness.toolkits.llms.errors.classifier import ErrorKind

    with patch(
        "myrm_agent_harness.agent.streaming.recovery.stream_recovery.classify_error",
        return_value=ErrorKind.TIMEOUT,
    ):
        result = await executor._handle_failover(RuntimeError("error"))

    assert result is False


@pytest.mark.asyncio
async def test_multi_tier_failover_cascade(ctx):
    """Multi-tier fallback candidates cascade in order across consecutive failures."""
    fb1 = MagicMock()
    fb1.model_name = "gpt-4o"
    fb2 = MagicMock()
    fb2.model_name = "deepseek-v3"
    rebuild_fn = MagicMock()

    executor = StreamExecutor(
        ctx=ctx,
        fallback_llms=[fb1, fb2],
        safety_fallback_llm=None,
        rebuild_agent_fn=rebuild_fn,
    )
    executor._compactor = FakeCompactor()

    from myrm_agent_harness.toolkits.llms.errors.classifier import ErrorKind

    with patch(
        "myrm_agent_harness.agent.streaming.recovery.stream_recovery.classify_error",
        return_value=ErrorKind.TIMEOUT,
    ):
        # 1st failover -> switches to fb1
        res1 = await executor._handle_failover(RuntimeError("error 1"))
        assert res1 is True
        assert executor.failover_used is False
        assert executor._fallback_index == 1
        rebuild_fn.assert_called_with(fb1)

        # 2nd failover -> switches to fb2
        res2 = await executor._handle_failover(RuntimeError("error 2"))
        assert res2 is True
        assert executor.failover_used is True
        assert executor._fallback_index == 2
        rebuild_fn.assert_called_with(fb2)

        # 3rd failover -> exhausted -> returns False
        res3 = await executor._handle_failover(RuntimeError("error 3"))
        assert res3 is False


@pytest.mark.asyncio
async def test_safety_fallback(ctx):
    """Safety block error triggers safety_fallback_llm."""
    safety_llm = MagicMock()
    safety_llm.model_name = "claude-safe"
    rebuild_fn = MagicMock()

    executor = StreamExecutor(
        ctx=ctx,
        fallback_llm=None,
        safety_fallback_llm=safety_llm,
        rebuild_agent_fn=rebuild_fn,
    )
    executor._compactor = FakeCompactor()

    from myrm_agent_harness.toolkits.llms.errors.classifier import ErrorKind

    with patch(
        "myrm_agent_harness.agent.streaming.recovery.stream_recovery.classify_error",
        return_value=ErrorKind.SAFETY_BLOCK,
    ):
        result = await executor._handle_failover(RuntimeError("content blocked"))

    assert result is True
    rebuild_fn.assert_called_once_with(safety_llm)
    events = executor._compactor.events
    safety_events = [e for e in events if isinstance(e, dict) and e.get("step_key") == "safety_fallback_active"]
    assert len(safety_events) == 1
    assert safety_events[0]["restart"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exc",
    [
        provider_error(
            "azure",
            400,
            "The response was filtered due to the prompt triggering Azure OpenAI's content management policy.",
        ),
        provider_error("azure", 400, {"error": {"message": "filtered", "code": "content_filter"}}),
    ],
    ids=["content management policy sentence", "content_filter error code"],
)
async def test_a_provider_content_filter_exception_reaches_the_safety_fallback(ctx, exc):
    """The provider's own content-filter rejection counts as a safety block, so the safety fallback model takes over."""
    safety_llm = MagicMock()
    safety_llm.model_name = "claude-safe"
    rebuild_fn = MagicMock()

    executor = StreamExecutor(
        ctx=ctx,
        fallback_llm=None,
        safety_fallback_llm=safety_llm,
        rebuild_agent_fn=rebuild_fn,
    )
    executor._compactor = FakeCompactor()

    result = await executor._handle_failover(exc)

    assert result is True
    rebuild_fn.assert_called_once_with(safety_llm)


# ─── _handle_safety_refusal_fallback ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_safety_refusal_fallback_triggers_on_refusal(ctx):
    """HTTP 200 safety refusal finish_reason triggers safety_fallback_llm."""
    safety_llm = MagicMock()
    safety_llm.model_name = "gpt-4o-safe"
    rebuild_fn = MagicMock()

    executor = StreamExecutor(
        ctx=ctx,
        fallback_llm=None,
        safety_fallback_llm=safety_llm,
        rebuild_agent_fn=rebuild_fn,
    )
    executor._compactor = FakeCompactor()

    tracker_mock = MagicMock()
    tracker_mock.last_finish_reason = "refusal"

    with patch(
        "myrm_agent_harness.utils.token_economics.tracker.get_token_tracker",
        return_value=tracker_mock,
    ):
        result = await executor._handle_safety_refusal_fallback()

    assert result is True
    assert executor.failover_used is True
    rebuild_fn.assert_called_once_with(safety_llm)
    events = executor._compactor.events
    safety_events = [e for e in events if isinstance(e, dict) and e.get("step_key") == "safety_fallback_active"]
    assert len(safety_events) == 1
    assert safety_events[0]["restart"] is True


@pytest.mark.asyncio
async def test_safety_refusal_fallback_skips_normal_finish_reason(ctx):
    """Normal finish_reason (e.g. 'stop') does NOT trigger refusal fallback."""
    executor = _make_executor(ctx)

    tracker_mock = MagicMock()
    tracker_mock.last_finish_reason = "stop"

    with patch(
        "myrm_agent_harness.utils.token_economics.tracker.get_token_tracker",
        return_value=tracker_mock,
    ):
        result = await executor._handle_safety_refusal_fallback()

    assert result is False
    assert executor.failover_used is False


@pytest.mark.asyncio
async def test_safety_refusal_fallback_skips_when_already_failed_over(ctx):
    """Refusal fallback must NOT fire twice (failover_used=True)."""
    safety_llm = MagicMock()
    executor = StreamExecutor(
        ctx=ctx,
        fallback_llm=None,
        safety_fallback_llm=safety_llm,
        rebuild_agent_fn=MagicMock(),
    )
    executor._compactor = FakeCompactor()
    executor.failover_used = True

    tracker_mock = MagicMock()
    tracker_mock.last_finish_reason = "content_filter"

    with patch(
        "myrm_agent_harness.utils.token_economics.tracker.get_token_tracker",
        return_value=tracker_mock,
    ):
        result = await executor._handle_safety_refusal_fallback()

    assert result is False


@pytest.mark.asyncio
async def test_safety_refusal_fallback_skips_without_safety_llm(ctx):
    """No safety_fallback_llm configured → silently skip."""
    executor = _make_executor(ctx)

    tracker_mock = MagicMock()
    tracker_mock.last_finish_reason = "refusal"

    with patch(
        "myrm_agent_harness.utils.token_economics.tracker.get_token_tracker",
        return_value=tracker_mock,
    ):
        result = await executor._handle_safety_refusal_fallback()

    assert result is False
    assert executor.failover_used is False


# ─── _handle_steering ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_steering_injection(ctx):
    """Steering token with pending messages injects new HumanMessage."""
    steering = MagicMock()
    steering.steering_applied = True
    steering.has_pending = True
    steering.collect_all_steering_messages.return_value = ["Do this instead"]
    ctx.steering_token = steering

    executor = _make_executor(ctx)
    collected = [AIMessage(content="previous response")]

    result = await executor._handle_steering(collected)

    assert result is True
    messages = ctx.agent_input["messages"]
    assert any(isinstance(m, HumanMessage) and "Do this instead" in m.content for m in messages)


@pytest.mark.asyncio
async def test_steering_no_pending(ctx):
    """No pending steering → returns False."""
    steering = MagicMock()
    steering.steering_applied = False
    steering.has_pending = False
    ctx.steering_token = steering

    executor = _make_executor(ctx)
    result = await executor._handle_steering([])

    assert result is False


# ─── _handle_subagent_notifications ──────────────────────────────────────────


@pytest.mark.asyncio
async def test_subagent_notifications_emits_event(ctx):
    """Subagent notification emits SUBAGENT_COMPLETION event."""
    ctx.drain_subagent_notifications = lambda: "Task done: summary"

    executor = _make_executor(ctx)
    result = await executor._handle_subagent_notifications([])

    assert result is False  # Does not trigger new iteration
    events = executor._compactor.events
    subagent_events = [
        e for e in events if isinstance(e, dict) and e.get("type") == AgentEventType.SUBAGENT_COMPLETION.value
    ]
    assert len(subagent_events) == 1


@pytest.mark.asyncio
async def test_subagent_notifications_none_returns_false(ctx):
    """No notification data → returns False without emitting."""
    ctx.drain_subagent_notifications = lambda: None

    executor = _make_executor(ctx)
    result = await executor._handle_subagent_notifications([])

    assert result is False
    assert len(executor._compactor.events) == 0


@pytest.mark.asyncio
async def test_subagent_notifications_no_callback(ctx):
    """No drain callback → returns False."""
    ctx.drain_subagent_notifications = None

    executor = _make_executor(ctx)
    result = await executor._handle_subagent_notifications([])

    assert result is False


@pytest.mark.asyncio
async def test_subagent_notifications_resume_mode(ctx):
    """Resume mode (Command) → returns False."""
    ctx.agent_input = Command(resume="val")
    ctx.drain_subagent_notifications = lambda: "something"

    executor = _make_executor(ctx)
    result = await executor._handle_subagent_notifications([])

    assert result is False


# ─── _emit_recovery_event ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_emit_recovery_event(ctx):
    """_emit_recovery_event puts a STATUS dict into compactor."""
    executor = _make_executor(ctx)
    await executor._emit_recovery_event("test_step", extra_field="value")

    events = executor._compactor.events
    assert len(events) == 1
    assert events[0]["type"] == AgentEventType.STATUS.value
    assert events[0]["step_key"] == "test_step"
    assert events[0]["extra_field"] == "value"


# ─── Rate-limit / Overloaded deferred failover ───────────────────────────────


@pytest.mark.asyncio
async def test_rate_limit_cascades_when_fallback_available(ctx):
    """RATE_LIMIT cascades to fallback after KeyPool exhausts (aligned with Vision chain)."""
    fallback_llm = MagicMock()
    fallback_llm.model_name = "gpt-4o-mini"
    rebuild_fn = MagicMock()

    executor = StreamExecutor(
        ctx=ctx,
        fallback_llm=fallback_llm,
        safety_fallback_llm=None,
        rebuild_agent_fn=rebuild_fn,
    )
    executor._compactor = FakeCompactor()

    from myrm_agent_harness.toolkits.llms.errors.classifier import ErrorKind

    with patch(
        "myrm_agent_harness.agent.streaming.recovery.stream_recovery.classify_error",
        return_value=ErrorKind.RATE_LIMIT,
    ):
        result = await executor._handle_failover(RuntimeError("429"))

    assert result is True
    rebuild_fn.assert_called_once_with(fallback_llm)
    assert executor._fallback_index == 1


@pytest.mark.asyncio
async def test_overloaded_defers_below_threshold(ctx):
    """OVERLOADED defers to transient retry when consecutive count < 3."""
    fallback_llm = MagicMock()
    fallback_llm.model_name = "gpt-4o-mini"

    executor = StreamExecutor(
        ctx=ctx,
        fallback_llm=fallback_llm,
        safety_fallback_llm=None,
        rebuild_agent_fn=MagicMock(),
    )
    executor._compactor = FakeCompactor()

    from myrm_agent_harness.toolkits.llms.errors.classifier import ErrorKind

    with patch(
        "myrm_agent_harness.agent.streaming.recovery.stream_recovery.classify_error",
        return_value=ErrorKind.OVERLOADED,
    ):
        for i in range(2):
            result = await executor._handle_failover(RuntimeError("529"))
            assert result is False, f"iteration {i}: should defer"
            assert executor.failover_used is False

    assert executor._consecutive_overloaded == 2


@pytest.mark.asyncio
async def test_overloaded_failovers_at_threshold(ctx):
    """OVERLOADED triggers failover after 3 consecutive errors."""
    fallback_llm = MagicMock()
    fallback_llm.model_name = "gpt-4o-mini"
    rebuild_fn = MagicMock()

    executor = StreamExecutor(
        ctx=ctx,
        fallback_llm=fallback_llm,
        safety_fallback_llm=None,
        rebuild_agent_fn=rebuild_fn,
    )
    executor._compactor = FakeCompactor()

    from myrm_agent_harness.toolkits.llms.errors.classifier import ErrorKind

    with patch(
        "myrm_agent_harness.agent.streaming.recovery.stream_recovery.classify_error",
        return_value=ErrorKind.OVERLOADED,
    ):
        for _ in range(2):
            assert await executor._handle_failover(RuntimeError("529")) is False

        result = await executor._handle_failover(RuntimeError("529"))

    assert result is True
    assert executor.failover_used is True
    assert executor._consecutive_overloaded == 3
    rebuild_fn.assert_called_once_with(fallback_llm)


@pytest.mark.asyncio
async def test_consecutive_overloaded_resets_on_success(ctx):
    """_consecutive_overloaded resets when set to 0 (simulating successful astream)."""
    fallback_llm = MagicMock()

    executor = StreamExecutor(
        ctx=ctx,
        fallback_llm=fallback_llm,
        safety_fallback_llm=None,
        rebuild_agent_fn=MagicMock(),
    )
    executor._compactor = FakeCompactor()

    from myrm_agent_harness.toolkits.llms.errors.classifier import ErrorKind

    with patch(
        "myrm_agent_harness.agent.streaming.recovery.stream_recovery.classify_error",
        return_value=ErrorKind.OVERLOADED,
    ):
        await executor._handle_failover(RuntimeError("529"))
        await executor._handle_failover(RuntimeError("529"))

    assert executor._consecutive_overloaded == 2

    executor._consecutive_overloaded = 0

    with patch(
        "myrm_agent_harness.agent.streaming.recovery.stream_recovery.classify_error",
        return_value=ErrorKind.OVERLOADED,
    ):
        result = await executor._handle_failover(RuntimeError("529"))

    assert result is False
    assert executor._consecutive_overloaded == 1


# ─── End-to-end: real classify → _handle_overflow (no mock on is_context_overflow) ──


class TestOverflowE2EClassifier:
    """Verify the full classify_error → is_context_overflow → _handle_overflow
    chain with REAL transport exceptions — no mock on is_context_overflow."""

    @pytest.fixture
    def executor(self, ctx):
        return _make_executor(ctx)

    @staticmethod
    def _make_rejection(message: str, status: int = 400) -> Exception:
        """The error the transport raises for a provider answer with *status* and a plain-text body."""
        return provider_error("openai", status, message)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "error_msg",
        [
            "Prompt exceeds max length",
            "tokens in request more than max tokens allowed",
            "total message size 5943865 exceeds limit 2097152",
            "This model's maximum context length is 128000 tokens. However, your messages resulted in 130000 tokens.",
        ],
    )
    async def test_real_overflow_triggers_compact(self, ctx, executor, error_msg):
        """Real provider errors (Z.AI, Kimi, OpenAI) go through full classify chain."""
        exc = self._make_rejection(error_msg)

        with patch(
            "myrm_agent_harness.agent.streaming.recovery.stream_recovery._emergency_compact",
            new_callable=AsyncMock,
            return_value=500,
        ) as compact_mock:
            result = await executor._handle_overflow(exc, 0)

        assert result is True, f"Expected overflow recovery for: {error_msg}"
        compact_mock.assert_called_once()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "error_msg",
        [
            "invalid json in request body",
            "model not found: gpt-99",
            "rate limit exceeded",
        ],
    )
    async def test_non_overflow_not_triggered(self, ctx, executor, error_msg):
        """Non-overflow errors should NOT trigger overflow recovery."""
        exc = self._make_rejection(error_msg)

        result = await executor._handle_overflow(exc, 0)

        assert result is False, f"Should NOT trigger overflow for: {error_msg}"

    @pytest.mark.asyncio
    async def test_stage2_truncation_on_retry1(self, ctx, executor):
        """Stage 2 (retries=1): real overflow triggers _truncate_oldest_rounds."""
        exc = self._make_rejection("Prompt exceeds max length")

        with patch(
            "myrm_agent_harness.agent.streaming.recovery.stream_recovery._truncate_oldest_rounds",
            return_value=300,
        ) as truncate_mock:
            result = await executor._handle_overflow(exc, 1)

        assert result is True
        truncate_mock.assert_called_once()

    @pytest.mark.asyncio
    async def test_retries_exhausted_with_real_error(self, ctx, executor):
        """retries >= MAX_OVERFLOW_RETRIES → compression_exhausted, no recovery."""
        exc = self._make_rejection("tokens in request more than max tokens allowed")

        result = await executor._handle_overflow(exc, 2)

        assert result is False
        assert ctx.stats.compression_exhausted is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "error_msg",
        [
            "上下文过长",
            "请压缩上下文后重试",
            "上下文超出限制",
            "上下文长度超过模型最大限制",
            "超出最大上下文窗口",
        ],
    )
    async def test_chinese_overflow_keywords(self, ctx, executor, error_msg):
        """Chinese overflow keywords are correctly detected."""
        exc = self._make_rejection(error_msg)

        with patch(
            "myrm_agent_harness.agent.streaming.recovery.stream_recovery._emergency_compact",
            new_callable=AsyncMock,
            return_value=200,
        ):
            result = await executor._handle_overflow(exc, 0)

        assert result is True, f"Chinese overflow not detected: {error_msg}"

    @pytest.mark.asyncio
    async def test_http_413_compound_overflow(self, ctx, executor):
        """HTTP 413 + 'too large' compound check triggers overflow."""
        exc = self._make_rejection("413 Request Entity Too Large", 413)

        with patch(
            "myrm_agent_harness.agent.streaming.recovery.stream_recovery._emergency_compact",
            new_callable=AsyncMock,
            return_value=100,
        ):
            result = await executor._handle_overflow(exc, 0)

        assert result is True

    @pytest.mark.asyncio
    async def test_compact_zero_falls_through_to_truncate(self, ctx, executor):
        """When _emergency_compact returns 0, falls through to _truncate_oldest_rounds."""
        exc = self._make_rejection("total message size 9999999 exceeds limit 2097152")

        with (
            patch(
                "myrm_agent_harness.agent.streaming.recovery.stream_recovery._emergency_compact",
                new_callable=AsyncMock,
                return_value=0,
            ),
            patch(
                "myrm_agent_harness.agent.streaming.recovery.stream_recovery._truncate_oldest_rounds",
                return_value=400,
            ) as truncate_mock,
        ):
            result = await executor._handle_overflow(exc, 0)

        assert result is True
        truncate_mock.assert_called_once()

    @pytest.mark.asyncio
    async def test_resume_mode_rejects_real_overflow(self, ctx, executor):
        """Resume mode (Command input) rejects recovery even for real overflow."""
        ctx.agent_input = Command(resume="some_val")
        exc = self._make_rejection("Prompt exceeds max length")

        result = await executor._handle_overflow(exc, 0)

        assert result is False
