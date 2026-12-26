"""Compress processor.

Compresses old tool calls when total context exceeds threshold.

Strategy:
1. Offload original content via on_compress_offload before compacting (lossy but traceable)
2. Collapse duplicate tool outputs into a back-reference, then compact old tool-call groups into
   identifier + metadata stubs built from tool-specific templates
3. keep_recent_calls survivor slots go first to results the model has not read yet (never compacted), then to the
   highest-priority read results, newest first among equals
4. Compact the lowest priority first, oldest first within a priority (compression_intent focus raises priority)
5. Smart fallback when the context still fills 95% of the window after compaction
6. Cold Cache Drain Architecture: bypass while the cache is hot (protects the Prompt Cache) or the turn's signed
   reasoning blocks are in flight (every block is bound to the messages compression rewrites)
7. Anti-Thrashing: skip compression when recent attempts saved <10% each (streak >= 2),
   with 90% hard-limit safety net to prevent OOM

IMPORTANT: Self-update reminder: once this file is updated, also update:
1. agent/context_management/PROMPT_CACHE_PRACTICE.md §4.1

[INPUT]
- infra.retention_helpers::extract_failed_tool_call_ids, extract_focus_files, extract_focus_modules, extract_user_goal_hint, effective_keep_recent_calls (POS: cross-processor retention contract)
- strategies.compactor.compactor::compress_messages_async (POS: priority-aware message compactor)
- strategies.compactor.smart_fallback::apply_smart_fallback (POS: extreme overflow fallback)
- core.message_origin::count_user_authored_messages (POS: Message-provenance primitives shared by the approval, security, memory-context and context-management layers.)
- core.thinking_blocks::carries_signed_blocks (POS: whether signed reasoning blocks are in flight)

[OUTPUT]
- CompressProcessor: priority-aware compression with keep_recent_calls survivor slots (unread results first) and compression_intent consumption

[POS]
Pipeline compress stage. Offloads and compacts old tool-call groups; honors compression_intent and shares keep_recent_calls and the unread-result rule with ActivePrune.
"""

import time
from dataclasses import replace

from langchain_core.messages import BaseMessage

from myrm_agent_harness.core.config.model_identity import DEFAULT_MAX_CONTEXT_TOKENS
from myrm_agent_harness.core.message_origin import count_user_authored_messages
from myrm_agent_harness.core.thinking_blocks import carries_signed_blocks
from myrm_agent_harness.utils.logger_utils import get_agent_logger
from myrm_agent_harness.utils.token_estimation import (
    estimate_messages_tokens,
)

from ...infra.context_budget import (
    DEFAULT_ESTIMATED_REMAINING_TURNS,
    calculate_context_budget,
    estimate_processor_context_tokens,
    resolve_budget_kwargs_from_metadata,
)
from ...infra.retention_helpers import (
    effective_keep_recent_calls,
    extract_failed_tool_call_ids,
    extract_focus_files,
    extract_focus_modules,
    extract_user_goal_hint,
)
from ...infra.schemas import (
    CANCEL_COMPACTION_METADATA_KEY,
    PRE_COMPACT_REPLACEMENT_SUMMARY_METADATA_KEY,
    ContextCompressEvictionCallback,
    ContextCompressOffloadCallback,
    ContextConfig,
    ContextSnapshotCallback,
)
from ...strategies.compactor.compactor import compress_messages_async
from ...strategies.compactor.smart_fallback import apply_smart_fallback
from ..base import BaseProcessor, ProcessorContext

logger = get_agent_logger(__name__)


class CompressProcessor(BaseProcessor):
    """Compress processor.

    When total context exceeds threshold:
    1. Locate all tool call pairs (AIMessage + ToolMessage)
    2. Keep keep_recent_calls groups intact: results the model has not read yet first, then the highest-priority read ones
    3. Replace the other read tool results with compact format (identifier + metadata)

    Cold Cache Drain Architecture (Hot Cache Bypass):
    - If cache is "hot" (last activity < 5 min) and below 90% physical limit,
      intercept and mark compaction_debt_pending to avoid breaking Prompt Cache
    - The same holds while the turn carries signed reasoning blocks, hot cache or not: compacting mid-run would make
      the provider refuse the blocks written after it. The debt is left to the drain that follows the turn.

    Anti-Thrashing Protection:
    - If last 2+ compressions each saved <10%, skip compression to protect Prompt Cache
    - 90% hard-limit safety net: always compress when nearing context overflow
    - Streak resets to 0 when an effective compression (>=10% savings) occurs
    """

    def __init__(
        self,
        max_context_tokens: int = DEFAULT_MAX_CONTEXT_TOKENS,
        tool_result_evict_threshold: int = 5000,
        compress_min_save: int = 3000,
        keep_recent_calls: int = 5,
        compress_start_ratio: float | None = None,
        on_compress_offload: ContextCompressOffloadCallback | None = None,
        on_compress_eviction: ContextCompressEvictionCallback | None = None,
        on_context_snapshot: ContextSnapshotCallback | None = None,
    ):
        self._on_compress_offload = on_compress_offload
        self._on_compress_eviction = on_compress_eviction
        self._on_context_snapshot = on_context_snapshot
        self.config = ContextConfig(
            max_context_tokens=max_context_tokens,
            tool_result_evict_threshold=tool_result_evict_threshold,
            compress_min_save=compress_min_save,
            keep_recent_calls=keep_recent_calls,
            compress_start_ratio=compress_start_ratio,
        )

    _ECO_THRESHOLD_FACTOR: float = 0.80
    _HOT_CACHE_WINDOW_SECONDS: float = 300.0  # 5 minutes

    @property
    def name(self) -> str:
        return "compress"

    def _is_eco_mode(self, context: ProcessorContext) -> bool:
        """Check if eco mode is active (budget pressure signal from business layer)."""
        return bool(context.metadata.get("eco_mode", False))

    def _should_bypass_for_hot_cache(self, context: ProcessorContext, current_tokens: int) -> bool:
        """Check whether compression waits for a later request: the cache is hot, or signed reasoning is in flight."""
        max_tokens = self.config.max_context_tokens or DEFAULT_MAX_CONTEXT_TOKENS
        if current_tokens >= max_tokens * 0.90:
            return False  # MUST compress synchronously to avoid OOM

        # Every signed block is bound to the messages compression rewrites; the debt is left to the drain after the turn.
        if carries_signed_blocks(context.messages):
            return True

        last_active = context.metadata.get("last_activity_time")
        return isinstance(last_active, (int, float)) and (time.time() - last_active < self._HOT_CACHE_WINDOW_SECONDS)

    def _budget_kwargs(self, context: ProcessorContext) -> dict[str, int]:
        return resolve_budget_kwargs_from_metadata(context.metadata)

    def _estimate_context_tokens(self, context: ProcessorContext) -> int:
        return estimate_processor_context_tokens(context.messages, context.metadata)

    async def should_process(self, context: ProcessorContext) -> bool:
        """Determine whether compression is needed (with hot cache bypass).

        Eco mode: when metadata['eco_mode'] is True, dynamic threshold is reduced by 20%.
        """
        if context.metadata.get(CANCEL_COMPACTION_METADATA_KEY) is True:
            return False
        if context.metadata.get(PRE_COMPACT_REPLACEMENT_SUMMARY_METADATA_KEY) is not None:
            return False

        total_tokens = self._estimate_context_tokens(context)
        cfg = self.config
        eco_mode = self._is_eco_mode(context)

        turn_count = count_user_authored_messages(context.messages)

        budget = calculate_context_budget(context.messages, cfg, **self._budget_kwargs(context))
        dynamic_threshold, _ = budget.calculate_dynamic_thresholds(
            turn_count=turn_count,
            estimated_remaining_turns=DEFAULT_ESTIMATED_REMAINING_TURNS,
        )

        if eco_mode:
            dynamic_threshold = int(dynamic_threshold * self._ECO_THRESHOLD_FACTOR)

        if dynamic_threshold != cfg.compress_threshold:
            eco_tag = " [Eco]" if eco_mode else ""
            logger.info(
                "Dynamic threshold: %d -> %d%s (turns=%d, tokens=%d)",
                cfg.compress_threshold,
                dynamic_threshold,
                eco_tag,
                turn_count,
                total_tokens,
            )

        if total_tokens < dynamic_threshold:
            return False

        from ...strategies.compression.compression_anti_thrash_guard import (
            should_block_automatic_compression,
        )

        max_tokens = cfg.max_context_tokens or DEFAULT_MAX_CONTEXT_TOKENS
        if should_block_automatic_compression(context.chat_id, total_tokens, max_tokens):
            return False

        # --- Cold Cache Drain Architecture (Hot Cache Bypass) ---
        if self._should_bypass_for_hot_cache(context, total_tokens):
            logger.info(
                "[Compress] Bypass (hot cache or signed reasoning in flight, tokens=%d), "
                "marking compaction_debt_pending",
                total_tokens,
            )
            context.metadata["compaction_debt_pending"] = True
            from ...tracking.task_metrics import get_task_metrics

            if context.chat_id:
                metrics = get_task_metrics(context.chat_id)
                if metrics:
                    metrics.compaction_debt_pending = True
            return False

        max_window = cfg.max_context_tokens or DEFAULT_MAX_CONTEXT_TOKENS
        ratio = total_tokens / max_window
        logger.info(
            "[Compress] triggered: tokens=%d, threshold=%d, max_window=%d, ratio=%.1f%%",
            total_tokens,
            dynamic_threshold,
            max_window,
            ratio * 100,
        )
        return True

    async def process(self, context: ProcessorContext) -> ProcessorContext:
        """Execute compression."""
        if context.metadata.get(CANCEL_COMPACTION_METADATA_KEY) is True:
            return context
        if context.metadata.get(PRE_COMPACT_REPLACEMENT_SUMMARY_METADATA_KEY) is not None:
            return context

        # Prompt Cache preservation: Skip compress during Resume or HITL session
        if self._should_skip_for_cache_preservation(context):
            logger.info(
                "[Compress] Skipped for Prompt Cache preservation (is_resume=%s, hitl_session_active=%s)",
                context.is_resume,
                context.merged_context.get("hitl_session_active"),
            )
            return context

        original_tokens = self._estimate_context_tokens(context)

        budget = calculate_context_budget(context.messages, self.config, **self._budget_kwargs(context))
        dynamic_min_save = budget.get_dynamic_compress_min_save()

        if dynamic_min_save != self.config.compress_min_save:
            remaining_ratio = budget.remaining_ratio if budget.remaining_ratio is not None else 1.0
            logger.info(
                "Dynamic compress_min_save: %d -> %d (remaining %.1f%%)",
                self.config.compress_min_save,
                dynamic_min_save,
                remaining_ratio * 100,
            )

        if self._on_context_snapshot:
            try:
                snapshot_path = await self._on_context_snapshot(
                    messages=context.messages,
                    chat_id=context.chat_id,
                    user_id=context.user_id,
                )
                if snapshot_path:
                    context.metadata["context_snapshot_path"] = snapshot_path
                    logger.info("[ContextSnapshot] saved to %s", snapshot_path)
            except Exception as exc:
                logger.warning("Context snapshot failed (non-blocking): %s", exc)

        effective_config = self.config
        eco_mode = self._is_eco_mode(context)
        if eco_mode:
            eco_keep = effective_keep_recent_calls(
                keep_recent_calls=self.config.keep_recent_calls,
                eco_mode=True,
            )
            effective_config = replace(self.config, keep_recent_calls=eco_keep)
            logger.info(
                "[Eco] keep_recent_calls: %d -> %d",
                self.config.keep_recent_calls,
                eco_keep,
            )

        context.messages, saved = await compress_messages_async(
            context.messages,
            dynamic_min_save=dynamic_min_save,
            config=effective_config,
            on_compress_offload=self._on_compress_offload,
            on_compress_eviction=self._on_compress_eviction,
            chat_id=context.chat_id,
            failed_tool_call_ids=extract_failed_tool_call_ids(context.metadata),
            focus_files=extract_focus_files(context.metadata),
            focus_modules=extract_focus_modules(context.metadata),
            user_goal_hint=extract_user_goal_hint(context.metadata),
        )

        after_compress_tokens = estimate_messages_tokens(context.messages)
        if after_compress_tokens >= self.config.max_context_tokens * 0.95:
            logger.warning(
                "Still at %d tokens after compression, applying smart fallback",
                after_compress_tokens,
            )
            context.messages, fallback_saved = await apply_smart_fallback(
                context.messages,
                max_tokens=int(self.config.max_context_tokens * 0.9),
            )
            saved += fallback_saved

        context.tokens_saved += saved
        new_tokens = estimate_messages_tokens(context.messages)
        savings_pct = saved / original_tokens if original_tokens > 0 else 0

        boundary_idx = self._find_compress_boundary(context.messages)
        if boundary_idx >= 0:
            context.metadata["last_compress_boundary_index"] = boundary_idx

        previous_count = context.metadata.get("compression_count", 0)
        compression_count = (previous_count if isinstance(previous_count, int) else 0) + 1
        context.metadata["compression_count"] = compression_count

        logger.info(
            "[Compress] done | saved: %d tokens (%d -> %d, %.1f%%) | boundary: #%s | count: %d",
            saved,
            original_tokens,
            new_tokens,
            savings_pct * 100,
            boundary_idx if boundary_idx >= 0 else "N/A",
            compression_count,
        )

        # Anti-thrashing: track compression effectiveness (persisted in TaskMetrics)
        from ...strategies.compression.compression_anti_thrash_guard import (
            record_compression_effectiveness,
        )

        record_compression_effectiveness(
            context.chat_id,
            original_tokens=original_tokens,
            tokens_saved=saved,
        )
        if context.chat_id:
            from ...tracking.task_metrics import get_task_metrics as _get_metrics

            metrics = _get_metrics(context.chat_id)
            if metrics:
                context.metadata["compression_ineffective_streak"] = metrics.compression_ineffective_streak

        from ...infra.cache_break_detector import get_cache_break_detector

        detector = get_cache_break_detector()
        if detector is not None:
            detector.notify_compaction()

        from ...strategies.compactor.pre_compact_context import (
            apply_pre_compact_after_protected_head,
        )

        context.messages = apply_pre_compact_after_protected_head(context.messages, context=context)

        return context

    def _find_compress_boundary(self, messages: list[BaseMessage]) -> int:
        for i in range(len(messages) - 1, -1, -1):
            msg = messages[i]
            if msg.type == "tool" and not self._is_compressed(msg):
                return i
        return -1

    def _is_compressed(self, tool_msg: BaseMessage) -> bool:
        content = str(tool_msg.content)
        return content.startswith("COMPACTED:")
