"""Pre-compaction memory recall and three-state decision control processor.

Runs before Compress / SessionNotes / Summarize when any compaction tier is about to execute.
Invokes ContextPreCompactCallback to inject protected recall block or short-circuit/replace compaction.

[INPUT]
- pipeline.processors.compress_processor::CompressProcessor (POS: 消息压缩处理器)
- pipeline.processors.session_notes_processor::SessionNotesProcessor (POS: 会话备忘录处理器)
- pipeline.processors.summarize_processor::SummarizeProcessor (POS: 会话摘要处理器)
- infra.retention_helpers::extract_user_goal_hint (POS: cross-processor retention contract)

[OUTPUT]
- PreCompactProcessor: 预压缩内存召回与三态生命周期控制处理器

[POS]
Pipeline processor that intercepts context compaction with three-state control (Cancel / Replace / Passthrough) and preserves durable memory.
"""

from __future__ import annotations

from myrm_agent_harness.agent.context_management.infra.retention_helpers import extract_user_goal_hint
from myrm_agent_harness.agent.context_management.infra.schemas import (
    CANCEL_COMPACTION_METADATA_KEY,
    MAIN_LLM_MAX_CONTEXT_TOKENS_METADATA_KEY,
    PRE_COMPACT_DECISION_METADATA_KEY,
    PRE_COMPACT_INJECTION_METADATA_KEY,
    PRE_COMPACT_MESSAGE_METADATA_KEY,
    PRE_COMPACT_REPLACEMENT_SUMMARY_METADATA_KEY,
    ContextPreCompactCallback,
    PreCompactAction,
    normalize_pre_compact_decision,
)
from myrm_agent_harness.agent.context_management.pipeline.processors.compress_processor import (
    CompressProcessor,
)
from myrm_agent_harness.agent.context_management.pipeline.processors.session_notes_processor import (
    SessionNotesProcessor,
)
from myrm_agent_harness.agent.context_management.pipeline.processors.summarize_processor import (
    SummarizeProcessor,
)
from myrm_agent_harness.core.config.model_identity import DEFAULT_MAX_CONTEXT_TOKENS
from myrm_agent_harness.utils.logger_utils import get_agent_logger
from myrm_agent_harness.utils.token_estimation import estimate_messages_tokens

from ..base import BaseProcessor, ProcessorContext

logger = get_agent_logger(__name__)


class PreCompactProcessor(BaseProcessor):
    """Inject semantic memory recall before compaction mutates the message list."""

    def __init__(
        self,
        *,
        compress_processor: CompressProcessor,
        summarize_processor: SummarizeProcessor,
        session_notes_processor: SessionNotesProcessor | None = None,
        on_pre_compact: ContextPreCompactCallback | None = None,
    ) -> None:
        self._compress_processor = compress_processor
        self._summarize_processor = summarize_processor
        self._session_notes_processor = session_notes_processor
        self._on_pre_compact = on_pre_compact

    @property
    def name(self) -> str:
        return "pre_compact"

    async def should_process(self, context: ProcessorContext) -> bool:
        if self._on_pre_compact is None:
            return False
        if context.metadata.get(PRE_COMPACT_MESSAGE_METADATA_KEY) is not None:
            return False

        tier = await self._resolve_compaction_tier(context)
        if tier is None:
            return False

        context.metadata["pre_compact_tier"] = tier
        return True

    async def process(self, context: ProcessorContext) -> ProcessorContext:
        if self._on_pre_compact is None:
            return context

        tier_obj = context.metadata.get("pre_compact_tier")
        tier = tier_obj if isinstance(tier_obj, str) else "compress"
        total_tokens = estimate_messages_tokens(context.messages)
        raw_max_tokens = (
            context.metadata.get(MAIN_LLM_MAX_CONTEXT_TOKENS_METADATA_KEY)
            or context.metadata.get("llm_max_context_tokens")
            or getattr(self._compress_processor.config, "llm_max_context_tokens", None)
            or self._compress_processor.config.max_context_tokens
            or DEFAULT_MAX_CONTEXT_TOKENS
        )
        max_tokens = int(raw_max_tokens) if isinstance(raw_max_tokens, (int, float, str)) else DEFAULT_MAX_CONTEXT_TOKENS
        pressure_ratio = min(total_tokens / max_tokens, 1.0) if max_tokens > 0 else 0.0
        user_goal_hint = extract_user_goal_hint(context.metadata)

        try:
            raw_result = await self._on_pre_compact(
                messages=context.messages,
                chat_id=context.chat_id,
                user_id=context.user_id,
                compaction_tier=tier,
                token_pressure_ratio=pressure_ratio,
                user_goal_hint=user_goal_hint,
            )
        except Exception as exc:
            logger.warning("[PreCompact] callback failed (non-blocking): %s", exc)
            return context

        decision = normalize_pre_compact_decision(raw_result)
        context.metadata[PRE_COMPACT_DECISION_METADATA_KEY] = decision

        # 1. Action = CANCEL
        if decision.action == PreCompactAction.CANCEL:
            # 90% hard-limit safety fence against context overflow / runaway OOM
            if pressure_ratio >= 0.90:
                logger.warning(
                    "[PreCompact] Compaction cancel VETOED by 90%% safety watermark fence "
                    "(pressure=%.2f >= 0.90); forcing passthrough compaction to prevent context overflow",
                    pressure_ratio,
                )
                context.operations.append(
                    f"pre_compact: cancel VETOED by 90% safety fence (pressure={pressure_ratio:.2f} >= 0.90)"
                )
            else:
                context.metadata[CANCEL_COMPACTION_METADATA_KEY] = True
                context.metadata["compaction_debt_pending"] = True
                context.operations.append(
                    f"pre_compact: compaction cancelled by extension hook (reason={decision.reason or 'unspecified'})"
                )
                from myrm_agent_harness.agent.context_management.tracking.task_metrics import get_task_metrics

                if context.chat_id:
                    metrics = get_task_metrics(context.chat_id)
                    if metrics:
                        metrics.compaction_debt_pending = True

                logger.info(
                    "[PreCompact] Compaction cancelled by extension hook: %s (debt marked pending)",
                    decision.reason or "unspecified",
                )
                return context

        # 2. Action = REPLACE
        elif decision.action == PreCompactAction.REPLACE:
            if decision.replacement_summary is not None:
                context.metadata[PRE_COMPACT_REPLACEMENT_SUMMARY_METADATA_KEY] = decision.replacement_summary
                context.structured_summary = decision.replacement_summary
                context.operations.append(
                    f"pre_compact: compaction replaced with external structured summary (reason={decision.reason or 'unspecified'})"
                )
                logger.info(
                    "[PreCompact] Compaction replaced with external/cheap structured summary: %s",
                    decision.reason or "unspecified",
                )
            else:
                logger.warning(
                    "[PreCompact] PreCompactAction.REPLACE specified but replacement_summary is None; falling back to passthrough"
                )

        # 3. Handle optional injection (e.g. semantic memory recall)
        if decision.injection is not None:
            injection = decision.injection
            context.metadata[PRE_COMPACT_MESSAGE_METADATA_KEY] = injection.message
            context.metadata[PRE_COMPACT_INJECTION_METADATA_KEY] = injection
            logger.info(
                "[PreCompact] prepared recall inject | tier=%s recalled=%d tokens~=%d query=%.80s",
                injection.compaction_tier,
                len(injection.recalled_ids),
                injection.token_estimate,
                injection.query,
            )

        return context

    async def _resolve_compaction_tier(self, context: ProcessorContext) -> str | None:
        if context.metadata.get("compaction_debt_pending") is True:
            return "debt_pending"

        if await self._compress_processor.should_process(context):
            return "compress"

        if self._session_notes_processor is not None and await self._session_notes_processor.should_process(context):
            return "session_notes"

        if await self._summarize_processor.should_process(context):
            return "summarize"

        return None
