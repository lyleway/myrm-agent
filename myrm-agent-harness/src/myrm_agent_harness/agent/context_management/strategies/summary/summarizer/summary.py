"""[INPUT]
- myrm_agent_harness.agent.context_management.strategies.summary.summarizer.audit::_record_summarize_to_metrics / _summarize_full_with_audit / _summarize_incremental_with_audit (POS: 摘要策略子包的一部分；由 __init__.py 聚合导出。)
- myrm_agent_harness.agent.context_management.strategies.summary.summarizer.budget::_cap_summary_if_needed (POS: 摘要策略子包的一部分；由 __init__.py 聚合导出。)
- myrm_agent_harness.utils.logger_utils::get_agent_logger (POS: Unified logging utilities. Provides consistent log format and convenience methods (step/success/error_detail) for project-wide log output.)
- myrm_agent_harness.utils.token_estimation::estimate_messages_tokens (POS: Token estimation infrastructure. Covers message-level tokens and bind-tools overhead for context budget / compress / summarize decisions.)
- myrm_agent_harness.agent.context_management.infra.schemas::ContextConfig / StructuredSummary (POS: Context management shared data structures. Defines compact format types, summary schemas, and configuration constants as)
- myrm_agent_harness.agent.context_management.strategies.summary.progress_timeout::SummaryProgressTracker (POS: Progress-aware timeout primitives for summarization. Decouples timeout detection from LLM invocation, allowing watchdog coroutines to observe liveness without coupling to specific streaming implementations.)
- myrm_agent_harness.agent.context_management.strategies.summary.summary_builder::TailExtractionResult / create_summary_message / extract_recent_messages_with_split_context (POS: Message reconstruction after summarisation.)
- myrm_agent_harness.agent.context_management.strategies.summary.summary_parser::extract_existing_summary / extract_messages_after_summary (POS: Summary parsing and message formatting utilities.)

[OUTPUT]
- summarize_messages_chunk: Pure full/incremental LLM summary kernel for one chunk without full-history reassembly.
- finalize_summarized_messages: Shared full-history reconciliation, preservation rescue, bloat capping, and message rebuild.
- generate_structured_summary: Generate structured summary and rebuild message list (pure in-memory).

[POS]
摘要策略子包的一部分；由 __init__.py 聚合导出。
"""

from __future__ import annotations

import hashlib
import re
import time
from typing import TYPE_CHECKING

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, SystemMessage

from myrm_agent_harness.agent.context_management.strategies.summary.summarizer.audit import (
    _record_summarize_to_metrics,
    _summarize_full_with_audit,
    _summarize_incremental_with_audit,
)
from myrm_agent_harness.agent.context_management.strategies.summary.summarizer.budget import (
    _cap_summary_if_needed,
)
from myrm_agent_harness.core.config.model_identity import DEFAULT_MAX_CONTEXT_TOKENS
from myrm_agent_harness.utils.logger_utils import get_agent_logger
from myrm_agent_harness.utils.token_estimation import (
    estimate_messages_tokens,
)

from ....infra.schemas import ContextConfig, StructuredSummary
from ..progress_timeout import (
    SummaryProgressTracker,
)
from ..summary_builder import (
    TailExtractionResult,
    create_summary_message,
    extract_protected_head,
    extract_recent_messages_with_split_context,
)
from ..summary_parser import (
    extract_existing_summary,
    extract_messages_after_summary,
)

if TYPE_CHECKING:
    from ..exact_anchor import ExactAnchorTable

logger = get_agent_logger(__name__)

_PRESERVE_TAG_PATTERN = re.compile(r"<preserve_context>(.*?)</preserve_context>", re.DOTALL | re.IGNORECASE)
_MAX_PRESERVE_CHARS = 2000


def _collect_preserved_context(
    messages: list[BaseMessage],
    exact_anchors: ExactAnchorTable,
) -> str | None:
    """Rescue ``<preserve_context>``, eviction-immune rules, and verified exact anchors."""
    from ....eviction_marks.marks import is_eviction_immune

    rescued_context_blocks: dict[str, str] = {}
    for msg in messages:
        content_str = str(msg.content)
        for match in _PRESERVE_TAG_PATTERN.findall(content_str):
            clean_match = match.strip()
            if not clean_match:
                continue
            if len(clean_match) > _MAX_PRESERVE_CHARS:
                clean_match = clean_match[:_MAX_PRESERVE_CHARS] + "\n...[TRUNCATED]"
            block_hash = hashlib.md5(clean_match.encode("utf-8")).hexdigest()
            if block_hash not in rescued_context_blocks:
                rescued_context_blocks[block_hash] = f"<preserve_context>\n{clean_match}\n</preserve_context>"

        if is_eviction_immune(msg):
            clean_val = content_str.strip()
            if clean_val:
                if len(clean_val) > _MAX_PRESERVE_CHARS:
                    clean_val = clean_val[:_MAX_PRESERVE_CHARS] + "\n...[TRUNCATED]"
                block_hash = hashlib.md5(clean_val.encode("utf-8")).hexdigest()
                if block_hash not in rescued_context_blocks:
                    rescued_context_blocks[block_hash] = (
                        f"<preserve_context>\n[IMMUNE RULE / EVICTION MARK]\n{clean_val}\n</preserve_context>"
                    )

    anchor_md = exact_anchors.format_markdown()
    if anchor_md:
        anchor_hash = hashlib.md5(anchor_md.encode("utf-8")).hexdigest()
        rescued_context_blocks[anchor_hash] = f"<preserve_context>\n{anchor_md}\n</preserve_context>"

    if not rescued_context_blocks:
        return None
    return "\n\n".join(rescued_context_blocks.values())


async def summarize_messages_chunk(
    messages: list[BaseMessage],
    llm: BaseChatModel,
    *,
    chat_id: str | None = None,
    existing_summary: StructuredSummary | None = None,
    focus_topic: str = "",
    turn_prefix_messages: list[BaseMessage] | None = None,
    progress_tracker: SummaryProgressTracker | None = None,
    exact_anchors: ExactAnchorTable | None = None,
    summarizer_max_context_tokens: int | None = None,
) -> StructuredSummary:
    """Run only the LLM full/incremental summary kernel on *messages* without history reassembly.

    Used directly by chunked ``slice_history`` loops so intermediate chunks do not run
    full-conversation tail extraction, bloat capping, preservation rescue, or metrics logging.
    """
    from ..exact_anchor import extract_exact_anchors
    from ..summary_auditor import extract_key_entities

    dump_path = ""
    entities = extract_key_entities(messages)
    anchors = exact_anchors if exact_anchors is not None else extract_exact_anchors(messages)
    extra_guard_kwargs: dict[str, int] = (
        {"max_context_override": summarizer_max_context_tokens}
        if summarizer_max_context_tokens is not None and summarizer_max_context_tokens > 0
        else {}
    )

    if existing_summary is not None:
        new_messages_only = extract_messages_after_summary(messages)
        if new_messages_only:
            return await _summarize_incremental_with_audit(
                llm,
                existing_summary,
                new_messages_only,
                dump_path,
                messages,
                entities,
                focus_topic=focus_topic,
                turn_prefix_messages=turn_prefix_messages,
                progress_tracker=progress_tracker,
                chat_id=chat_id,
                exact_anchors=anchors,
                **extra_guard_kwargs,
            )
        existing_summary.context_dump_path = dump_path
        logger.warning(" No new content, keeping existing summary")
        return existing_summary

    return await _summarize_full_with_audit(
        llm,
        messages,
        dump_path,
        entities,
        focus_topic=focus_topic,
        turn_prefix_messages=turn_prefix_messages,
        progress_tracker=progress_tracker,
        chat_id=chat_id,
        exact_anchors=anchors,
        **extra_guard_kwargs,
    )


def finalize_summarized_messages(
    messages: list[BaseMessage],
    summary: StructuredSummary,
    *,
    chat_id: str | None = None,
    config: ContextConfig | None = None,
    pre_compact_message: BaseMessage | None = None,
    exact_anchors: ExactAnchorTable | None = None,
    tail_result: TailExtractionResult | None = None,
    original_tokens: int | None = None,
    is_incremental: bool = False,
    start_monotonic: float | None = None,
) -> tuple[list[BaseMessage], StructuredSummary]:
    """Reconcile, rescue preservation blocks/anchors, cap bloat, and rebuild full history once."""
    from ....infra.schemas import DEFAULT_CONTEXT_CONFIG
    from ..dropped_manifest import build_dropped_manifest
    from ..exact_anchor import extract_exact_anchors
    from ..execution_state_validator import reconcile_summary_execution_state

    cfg = config or DEFAULT_CONTEXT_CONFIG
    resolved_original_tokens = (
        original_tokens if original_tokens is not None else estimate_messages_tokens(messages)
    )
    if tail_result is None:
        tail_budget = int(
            (cfg.max_context_tokens or DEFAULT_MAX_CONTEXT_TOKENS)
            * getattr(cfg, "tail_budget_ratio", 0.20)
        )
        tail_result = extract_recent_messages_with_split_context(messages, tail_budget)
    recent_messages = list(tail_result.messages)
    anchors = exact_anchors if exact_anchors is not None else extract_exact_anchors(messages)

    summary = reconcile_summary_execution_state(summary, chat_id, messages)

    if chat_id:
        try:
            from myrm_agent_harness.agent.sub_agents.branch_scoped_compaction import (
                merge_subagent_handovers_into_summary,
            )

            summary = merge_subagent_handovers_into_summary(summary, chat_id)
        except Exception as e:
            logger.debug("[Summarize] Failed to merge subagent branch handovers: %s", e)

    protected_head = extract_protected_head(messages)
    protected_ids = {id(m) for m in protected_head}
    recent_messages = [m for m in recent_messages if id(m) not in protected_ids]

    summary.dropped_manifest = build_dropped_manifest(
        messages,
        protected_ids=protected_ids,
        recent_ids={id(m) for m in recent_messages},
    )
    if summary.dropped_manifest:
        logger.warning(
            " Summary dropped %d user constraint snippet(s) from context: %s",
            len(summary.dropped_manifest),
            summary.dropped_manifest,
        )

    protected_head = [
        msg
        for msg in protected_head
        if not (isinstance(msg, SystemMessage) and str(msg.content).startswith("[SYSTEM: PRESERVED CONTEXT]"))
    ]

    combined_preserved = _collect_preserved_context(messages, anchors)
    summary = _cap_summary_if_needed(
        summary,
        resolved_original_tokens,
        recent_messages,
        chat_id,
        preserved_context=combined_preserved,
    )

    summary_message = create_summary_message(summary, chat_id, preserved_context=combined_preserved)
    middle_messages: list[BaseMessage] = [summary_message]
    if pre_compact_message is not None:
        middle_messages = [pre_compact_message, summary_message]

    new_messages = protected_head + middle_messages + recent_messages
    new_tokens = estimate_messages_tokens(new_messages)
    saved_tokens = resolved_original_tokens - new_tokens

    logger.warning(
        " Summary done: %d -> %d tokens (saved %d)",
        resolved_original_tokens,
        new_tokens,
        saved_tokens,
    )

    mode_detail = "incremental" if is_incremental else "full"
    elapsed_ms = int((time.monotonic() - start_monotonic) * 1000) if start_monotonic is not None else 0
    _record_summarize_to_metrics(
        saved_tokens,
        f"Summarized {len(messages)} messages ({mode_detail})",
        elapsed_ms=elapsed_ms,
    )

    return new_messages, summary


async def generate_structured_summary(
    messages: list[BaseMessage],
    llm: BaseChatModel,
    chat_id: str | None = None,
    existing_summary: StructuredSummary | None = None,
    config: ContextConfig | None = None,
    focus_topic: str = "",
    pre_compact_message: BaseMessage | None = None,
    progress_tracker: SummaryProgressTracker | None = None,
    *,
    summarizer_max_context_tokens: int | None = None,
) -> tuple[list[BaseMessage], StructuredSummary]:
    """Generate structured summary and rebuild message list (pure in-memory).

    Two modes:
    1. Full: generate a complete new summary
    2. Incremental: merge new content into an existing summary
    """
    _summarize_start = time.monotonic()

    from ....infra.schemas import DEFAULT_CONTEXT_CONFIG
    from ..exact_anchor import extract_exact_anchors

    cfg = config or DEFAULT_CONTEXT_CONFIG

    if existing_summary is None:
        existing_summary = extract_existing_summary(messages)

    is_incremental = existing_summary is not None
    mode_str = "incremental" if is_incremental else "full"
    logger.warning(" Starting context summary (%s)...", mode_str)

    tail_budget = int(
        (cfg.max_context_tokens or DEFAULT_MAX_CONTEXT_TOKENS)
        * getattr(cfg, "tail_budget_ratio", 0.20)
    )
    tail_result: TailExtractionResult = extract_recent_messages_with_split_context(messages, tail_budget)
    original_tokens = estimate_messages_tokens(messages)
    exact_anchors = extract_exact_anchors(messages)
    turn_prefix_messages = tail_result.turn_prefix_messages if tail_result.is_split_turn else None

    summary = await summarize_messages_chunk(
        messages=messages,
        llm=llm,
        chat_id=chat_id,
        existing_summary=existing_summary,
        focus_topic=focus_topic,
        turn_prefix_messages=turn_prefix_messages,
        progress_tracker=progress_tracker,
        exact_anchors=exact_anchors,
        summarizer_max_context_tokens=summarizer_max_context_tokens,
    )

    return finalize_summarized_messages(
        messages,
        summary,
        chat_id=chat_id,
        config=cfg,
        pre_compact_message=pre_compact_message,
        exact_anchors=exact_anchors,
        tail_result=tail_result,
        original_tokens=original_tokens,
        is_incremental=is_incremental,
        start_monotonic=_summarize_start,
    )


# ---------------------------------------------------------------------------
# Summary budget calculation
# ---------------------------------------------------------------------------

