"""Streaming execution engine — recovery and loop control strategies Mixin.

[INPUT]
- agent._internals.agent_recovery (POS: message compression/truncation utilities)
- agent.context_management.infra.runtime_window_clamp (POS: run-scoped route-specific downward window clamp and shared overflow retry bound)
- toolkits.llms.errors.classifier (POS: error classification)
- toolkits.llms.reliability.jittered_backoff (POS: jittered backoff)
- toolkits.llms.adapters.safety_termination_detector (POS: Safety termination detector)
- utils.token_economics.tracker (POS: LLM call metadata tracker)
- agent.streaming.recovery.stream_recovery_oneshot (POS: one-shot recovery strategies)
- agent.streaming.recovery.stream_recovery_continuation (POS: steering, subagent, and goal continuation recovery)
- agent.streaming.recovery.stream_recovery_window (POS: provider rate-limit window recovery)
- toolkits.llms.errors.provider_window (POS: provider-stated retry boundary for the transient backoff floor)
- agent.streaming.recovery.stream_recovery_truncation (POS: length truncation recovery)
- agent.streaming.recovery.stream_recovery_turn_end (POS: iteration-limit grace summary and empty-response recovery)

[OUTPUT]
- StreamRecoveryMixin: used by StreamExecutor via multiple inheritance

[POS]
StreamRecoveryMixin composes overflow, deferred failover (429 never failover unless quota exhausted; 529 after 3 consecutive; emits `model_failover_unconfigured` when failoverable but no fallback LLM), safety refusal fallback (HTTP 200 refusal/content_filter → safety_fallback_llm), provider-window recovery (exact in-turn wait / goal park / fail-fast on a stated reset, via ProviderWindowRecoveryMixin), transient retry (short-circuits on is_quota_exhausted; honors an in-turn Retry-After as the backoff floor), and the mixins that hold the other strategies: one-shot (a single targeted fix per provider error), turn-end (iteration-limit with grace-call summary, empty-response), truncation, steering, subagent, and goal continuation.

"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, cast

from langgraph.types import Command

from myrm_agent_harness.agent._internals.agent_recovery import (
    emergency_compact as _emergency_compact,
)
from myrm_agent_harness.agent._internals.agent_recovery import (
    truncate_oldest_rounds as _truncate_oldest_rounds,
)
from myrm_agent_harness.agent.context_management.infra.runtime_window_clamp import (
    MAX_OVERFLOW_RETRIES,
    apply_runtime_window_clamp,
    get_runtime_clamped_window,
    record_runtime_clamped_window,
)
from myrm_agent_harness.agent.streaming.recovery.context_pressure_gate import CONTEXT_OVERFLOW_TERMINAL_CODE
from myrm_agent_harness.toolkits.llms.errors.classifier import (
    ErrorKind,
    classify_error,
    is_context_overflow,
    is_quota_exhausted,
)
from myrm_agent_harness.toolkits.llms.errors.provider_window import WindowKind, extract_provider_window
from myrm_agent_harness.utils.logger_utils import get_agent_logger

from .stream_recovery_continuation import StreamContinuationRecoveryMixin
from .stream_recovery_oneshot import OneshotRecoveryMixin, _resolve_model_name_from_ctx
from .stream_recovery_turn_end import StreamTurnEndRecoveryMixin
from .stream_recovery_window import ProviderWindowRecoveryMixin

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel
    from langchain_core.messages import BaseMessage

    from myrm_agent_harness.agent.base_agent import AgentGraph
    from myrm_agent_harness.agent.streaming.stream_compactor import StreamCompactor
    from myrm_agent_harness.agent.streaming.stream_executor import StreamContext


logger = get_agent_logger(__name__)

_MAX_OVERFLOW_RETRIES = MAX_OVERFLOW_RETRIES
_MAX_CONSECUTIVE_OVERLOADED_BEFORE_FAILOVER = 3
_SUMMARY_OUTPUT_CAP_TOKENS = 32_768


def _overflow_focus_topic(ctx: object) -> str:
    """Best-effort user goal hint for overflow summaries (empty when absent)."""
    try:
        from myrm_agent_harness.agent.context_management.infra.schemas import (
            CompressionIntent,
        )

        merged = getattr(ctx, "merged_context", None)
        if not isinstance(merged, dict):
            return ""
        intent = CompressionIntent.from_object(merged.get("compression_intent"))
        hint = getattr(intent, "user_goal_hint", "") if intent is not None else ""
        return hint if isinstance(hint, str) else ""
    except Exception:
        return ""


class StreamRecoveryMixin(
    StreamContinuationRecoveryMixin,
    StreamTurnEndRecoveryMixin,
    OneshotRecoveryMixin,
    ProviderWindowRecoveryMixin,
):
    """Error recovery strategy collection, used by StreamExecutor via multiple inheritance.

    One-shot handlers (thinking_signature, reasoning_mandatory, duplicate_tool_use_id, image_shrink,
    media_rejected, allowed_tools_tool_choice_rejected, long_context_tier) are provided by OneshotRecoveryMixin.

    All methods access StreamExecutor attributes via self:
    _ctx, _compactor, _fallback_llm, _safety_fallback_llm,
    _rebuild_agent_fn, failover_used, _consecutive_overloaded, streaming_final_answer
    """

    _fallback_llm: BaseChatModel | None
    _safety_fallback_llm: BaseChatModel | None
    _rebuild_agent_fn: object
    _ctx: StreamContext
    _compactor: StreamCompactor
    failover_used: bool
    _consecutive_overloaded: int

    def _rebind_agent_after_rebuild(self, new_llm: BaseChatModel) -> None:
        """Rebuild the agent graph for a different LLM and re-bind the active stream."""
        rebuild_fn = cast("Callable[[BaseChatModel], AgentGraph]", self._rebuild_agent_fn)
        self._ctx.agent = rebuild_fn(new_llm)
        self._ctx.llm = new_llm

    async def _handle_overflow(self, exc: Exception, retries: int) -> bool:
        """Progressive overflow recovery with run-scoped downward clamp and progress-required gate."""
        if not is_context_overflow(exc):
            return False
        if retries >= _MAX_OVERFLOW_RETRIES:
            self._ctx.stats.compression_exhausted = True
            logger.warning(" Context overflow recovery exhausted after %d retries", retries)
            return False

        ctx = self._ctx
        if isinstance(ctx.agent_input, Command):
            logger.warning(" Resume mode overflow, cannot compact — giving up")
            return False

        assert not isinstance(ctx.agent_input, Command)
        messages_dict = ctx.agent_input
        messages = cast(list["BaseMessage"], messages_dict.get("messages", []))

        raw_merged = getattr(ctx, "merged_context", None)
        merged = raw_merged if isinstance(raw_merged, dict) else None
        ctx_llm = getattr(ctx, "llm", None)

        clamped_window = record_runtime_clamped_window(
            merged,
            ctx_llm,
            exc,
            fallback_ctx=ctx,
        )
        if clamped_window is not None:
            logger.warning(" Context overflow reported total window %d — clamped active route", clamped_window)

        saved = 0
        step_key = "context_compaction"

        if retries == 0:
            llm = ctx_llm or getattr(self, "_fallback_llm", None)
            if llm is not None:
                try:
                    from myrm_agent_harness.agent.context_management.infra.schemas import ContextConfig
                    from myrm_agent_harness.agent.context_management.strategies.summary.summarizer import (
                        generate_structured_summary,
                    )
                    from myrm_agent_harness.utils.token_estimation import estimate_messages_tokens

                    orig_tokens = estimate_messages_tokens(messages)
                    summary_kwargs: dict[str, object] = {
                        "messages": messages,
                        "llm": llm,
                        "chat_id": getattr(ctx, "message_id", None),
                        "focus_topic": _overflow_focus_topic(ctx),
                    }
                    active_clamp = clamped_window or get_runtime_clamped_window(merged, llm, fallback_ctx=ctx)
                    if active_clamp is not None:
                        effective_window = apply_runtime_window_clamp(active_clamp, merged, llm, fallback_ctx=ctx)
                        summary_kwargs["config"] = ContextConfig(max_context_tokens=effective_window)
                        summary_kwargs["summarizer_max_context_tokens"] = effective_window
                    new_messages, _ = await generate_structured_summary(**summary_kwargs)  # type: ignore[arg-type]
                    new_tokens = estimate_messages_tokens(new_messages)
                    if new_tokens > _SUMMARY_OUTPUT_CAP_TOKENS:
                        logger.warning(" Context overflow Tier 1 summary oversized (%d tokens) — falling through", new_tokens)
                    elif orig_tokens - new_tokens > 0:
                        saved = orig_tokens - new_tokens
                        messages.clear()
                        messages.extend(new_messages)
                        logger.warning(" Context overflow Tier 1 structured summary freed %d tokens", saved)
                except Exception as e:
                    logger.warning(" Context overflow Tier 1 structured summary failed: %s", e)

            if saved == 0:
                saved = await _emergency_compact(messages)
                if saved > 0:
                    logger.warning(" Context overflow Tier 2 emergency compaction freed %d tokens", saved)

            if saved == 0:
                saved = _truncate_oldest_rounds(messages)
                step_key = "context_truncation"
        else:
            saved = _truncate_oldest_rounds(messages)
            step_key = "context_truncation"

        if saved <= 0:
            ctx.stats.compression_exhausted = True
            logger.warning(" Context overflow recovery made no progress (saved=0) — failing fast")
            await self._emit_recovery_event(
                "context_overflow_exhausted",
                restart=False,
                terminal_code=CONTEXT_OVERFLOW_TERMINAL_CODE,
                freed_tokens=0,
            )
            return False

        logger.warning(" Context overflow stage %d/%d: freed %d tokens, retrying", retries + 1, _MAX_OVERFLOW_RETRIES, saved)
        await self._emit_recovery_event(step_key, restart=True, freed_tokens=saved)
        self.streaming_final_answer = False
        return True

    async def _handle_failover(self, exc: Exception) -> bool:
        """Handle LLM failover: switch to backup model + retry. Returns True if should continue."""
        error_kind = classify_error(exc)

        # Determine target fallback candidate
        if error_kind == ErrorKind.SAFETY_BLOCK:
            target_fallback_llm = self._safety_fallback_llm
            fallback_type = "safety_fallback"
        else:
            fallback_type = "fallback"
            fallback_candidates = getattr(self, "_fallback_llms", None) or (
                [self._fallback_llm] if self._fallback_llm else []
            )
            curr_idx = getattr(self, "_fallback_index", 0)
            if curr_idx < len(fallback_candidates):
                target_fallback_llm = fallback_candidates[curr_idx]
            else:
                target_fallback_llm = None

        logger.warning(
            " LLM error: %s (failoverable=%s, %s=%s)",
            error_kind.value,
            error_kind.is_failoverable,
            fallback_type,
            "ready" if target_fallback_llm and not self.failover_used else "none",
        )

        can_failover = error_kind.is_failoverable or (error_kind == ErrorKind.AUTH and target_fallback_llm is not None)
        if not can_failover or self.failover_used:
            return False

        if target_fallback_llm is None:
            if self._should_hint_missing_fallback(error_kind, exc):
                await self._emit_failover_unconfigured_hint(error_kind)
            return False

        if error_kind == ErrorKind.OVERLOADED:
            self._consecutive_overloaded += 1
            if self._consecutive_overloaded < _MAX_CONSECUTIVE_OVERLOADED_BEFORE_FAILOVER:
                logger.warning(
                    " Overloaded (%d/%d): deferring to transient retry",
                    self._consecutive_overloaded,
                    _MAX_CONSECUTIVE_OVERLOADED_BEFORE_FAILOVER,
                )
                return False

        if error_kind == ErrorKind.SAFETY_BLOCK:
            self.failover_used = True
        else:
            self._fallback_index = getattr(self, "_fallback_index", 0) + 1
            fallback_candidates = getattr(self, "_fallback_llms", [])
            if self._fallback_index >= len(fallback_candidates):
                self.failover_used = True

        self._rebind_agent_after_rebuild(target_fallback_llm)
        fallback_model = getattr(target_fallback_llm, "model_name", None) or getattr(
            target_fallback_llm, "model", "backup"
        )

        logger.warning(
            " Failover: %s → switching to %s (step %s)",
            error_kind.value,
            fallback_model,
            getattr(self, "_fallback_index", 1),
        )

        step_key = "safety_fallback_active" if error_kind == ErrorKind.SAFETY_BLOCK else "model_failover"

        await self._emit_recovery_event(
            step_key,
            error_kind=error_kind.value,
            fallback_model=fallback_model,
            restart=True,
        )
        from_model = _resolve_model_name_from_ctx(self._ctx) or "primary"
        await self._emit_failover_sse_notify(
            error_kind=error_kind,
            from_model=from_model,
            to_model=str(fallback_model),
            error_message=str(exc),
        )
        self.streaming_final_answer = False
        return True

    async def _emit_failover_sse_notify(
        self,
        *,
        error_kind: ErrorKind,
        from_model: str,
        to_model: str,
        error_message: str | None,
    ) -> None:
        """Mirror stream-recovery failover into MODEL_FAILOVER SSE for WebUI toasts."""
        from myrm_agent_harness.toolkits.llms.fallback import FailoverEvent
        from myrm_agent_harness.toolkits.llms.fallback.context import (
            get_active_failover_emitter,
        )

        emitter = get_active_failover_emitter()
        if emitter is None:
            return
        try:
            await emitter.emit_failover(
                FailoverEvent(
                    from_model=from_model,
                    to_model=to_model,
                    reason=error_kind.to_failover_reason(),
                    error_message=error_message,
                )
            )
        except Exception as emit_exc:
            logger.warning(" Failover SSE notify failed: %s", emit_exc)

    async def _emit_failover_unconfigured_hint(self, error_kind: ErrorKind) -> None:
        """Emit STATUS when failover is possible but no fallback LLM is configured."""
        if getattr(self, "failover_unconfigured_notified", False):
            return
        self.failover_unconfigured_notified = True
        step_key = (
            "safety_fallback_unconfigured" if error_kind == ErrorKind.SAFETY_BLOCK else "model_failover_unconfigured"
        )
        logger.warning(
            " Failover skipped: no %s LLM configured (%s)",
            "safety fallback" if error_kind == ErrorKind.SAFETY_BLOCK else "fallback",
            error_kind.value,
        )
        await self._emit_recovery_event(step_key, error_kind=error_kind.value)

    @staticmethod
    def _should_hint_missing_fallback(error_kind: ErrorKind, exc: Exception | None = None) -> bool:
        """Hint only when missing fallback is the blocker (not deferred-retry kinds, unless quota is exhausted)."""
        if exc is not None and is_quota_exhausted(exc):
            return True
        return error_kind not in (ErrorKind.RATE_LIMIT, ErrorKind.OVERLOADED)

    async def _handle_safety_refusal_fallback(self) -> bool:
        """Fallback on HTTP 200 safety refusal (finish_reason in SAFETY_FINISH_REASONS).

        When the LLM returns a successful response but with a safety-related
        finish_reason (e.g. ``refusal``, ``content_filter``, ``SAFETY``), the
        response is typically empty. Without this handler, it falls through to
        ``_handle_empty_response`` which wastes 2 retries on a deterministic
        refusal, then raises FORMAT_ERROR (non-failoverable) — making the
        configured ``safety_fallback_llm`` unreachable.

        This handler intercepts the safety refusal *before* the empty-response
        retry path and routes it through the existing safety fallback mechanism.

        Returns True when a safety fallback was activated (caller should ``continue``).
        """
        from myrm_agent_harness.toolkits.llms.adapters.safety_termination_detector import (
            detect_safety_termination,
        )
        from myrm_agent_harness.utils.token_economics.tracker import get_token_tracker

        tracker = get_token_tracker()
        if tracker is None:
            return False

        finish_reason = tracker.last_finish_reason
        if not finish_reason or not detect_safety_termination(finish_reason):
            return False

        if self._safety_fallback_llm is None or self.failover_used:
            logger.warning(
                " Safety refusal (finish_reason=%s) but no fallback available (fallback_used=%s)",
                finish_reason,
                self.failover_used,
            )
            return False

        self.failover_used = True
        self._rebind_agent_after_rebuild(self._safety_fallback_llm)
        fallback_model = getattr(self._safety_fallback_llm, "model_name", None) or getattr(
            self._safety_fallback_llm, "model", "backup"
        )

        logger.warning(
            " Safety refusal fallback: finish_reason=%s → switching to %s",
            finish_reason,
            fallback_model,
        )

        await self._emit_recovery_event(
            "safety_fallback_active",
            error_kind=ErrorKind.SAFETY_BLOCK.value,
            fallback_model=fallback_model,
            restart=True,
        )
        self.streaming_final_answer = False
        return True

    async def _handle_transient_retry(self, exc: Exception, retries: int) -> bool:
        """Handle transient errors via jittered backoff. Returns True to retry."""
        from myrm_agent_harness.toolkits.llms.reliability.jittered_backoff import (
            calculate_adaptive_jittered_delay,
            is_paas_overload_error,
            paas_overload_retry_ceiling,
        )

        error_kind = classify_error(exc)

        transient_kinds = {
            ErrorKind.RATE_LIMIT,
            ErrorKind.OVERLOADED,
            ErrorKind.TIMEOUT,
        }
        if error_kind not in transient_kinds:
            return False

        # Permanent / non-transient quota exhaustion cannot recover via transient backoff
        if is_quota_exhausted(exc):
            logger.warning(" Non-transient quota exhausted; bypassing transient retry loop: %s", str(exc)[:100])
            return False

        is_paas_1305 = is_paas_overload_error(exc)
        max_transient_retries = paas_overload_retry_ceiling() if is_paas_1305 else 15
        if retries >= max_transient_retries:
            logger.warning(
                " Transient retry exhausted after %d attempts for %s (paas_1305=%s)",
                retries,
                error_kind.value,
                is_paas_1305,
            )
            return False

        # Only an in-turn wait may floor the backoff; a longer boundary is not waited out here.
        hint = extract_provider_window(exc)
        retry_after_s = hint.wait_s if hint is not None and hint.kind is WindowKind.IN_TURN else None

        delay_seconds, stage_label = calculate_adaptive_jittered_delay(
            attempt=retries + 1,
            error=exc,
            base_delay=2.0,
            max_delay=60.0,
            retry_after=retry_after_s,
        )

        ctx = getattr(self, "_ctx", None)
        if ctx is not None and getattr(ctx, "retry_state", None) is not None and is_paas_1305:
            ctx.retry_state = ctx.retry_state.with_paas_1305_incremented()

        reason_label = stage_label or error_kind.value

        logger.warning(
            " Transient error (%s): %s. Jittered Retry attempt %d/%d in %.2fs (label=%s)",
            error_kind.value,
            str(exc)[:100],
            retries + 1,
            max_transient_retries,
            delay_seconds,
            reason_label,
        )

        await self._emit_recovery_event(
            "transient_retry",
            error_kind=error_kind.value,
            reason_label=reason_label,
            delay_ms=int(delay_seconds * 1000),
            attempt=retries + 1,
            restart=True,
        )

        if not await self._sleep_unless_cancelled(delay_seconds):
            return False

        self.streaming_final_answer = False
        return True
