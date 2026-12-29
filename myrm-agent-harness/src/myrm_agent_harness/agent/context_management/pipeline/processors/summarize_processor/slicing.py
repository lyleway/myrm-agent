"""Window resolution and turn-safe chunked ``slice_history`` planning for SummarizeProcessor.

[INPUT]
- core.config.model_identity::DEFAULT_MAX_CONTEXT_TOKENS (POS: fallback context window SSOT)
- core.message_origin::is_user_authored_human_message (POS: distinguish genuine user turns from synthetic messages)
- toolkits.llms.utils.model_utils::get_model_context_limit (POS: model context window introspection)
- agent.context_management.infra.compactor_guard::CompactorSafetyVerdict (POS: preflight safety verdict)
- agent.context_management.infra.runtime_window_clamp::apply_runtime_window_clamp (POS: run-scoped route-specific downward clamp)
- agent.context_management.infra.schemas::ContextConfig / StructuredSummary / MAIN_LLM_MAX_CONTEXT_TOKENS_METADATA_KEY / SUMMARIZER_MAX_CONTEXT_TOKENS_METADATA_KEY (POS: context config, metadata keys, and summary schema)
- agent.context_management.pipeline.base::ProcessorContext (POS: pipeline processor context)
- agent.context_management.strategies.summary.summarizer::finalize_summarized_messages (POS: full-history reconciliation, preservation rescue, bloat capping, and message rebuild)
- agent.context_management.strategies.summary.summarizer.guard::_AUX_CONTEXT_SAFETY_RATIO / _AUX_PROMPT_OVERHEAD (POS: downstream aux guard ceiling alignment)
- agent.context_management.strategies.summary.summary_builder::extract_recent_messages (POS: verbatim recent tail extraction)
- agent.context_management.strategies.summary.summary_parser::extract_existing_summary / is_summary_message (POS: summary marker parsing)
- utils.token_estimation::estimate_messages_tokens (POS: message token estimation)

[OUTPUT]
- SlicePlan: validated turn-safe slice plan ready for iterative LLM summarization
- resolve_main_context_window(): physical context window of the main session model
- resolve_effective_main_config(): copy of ContextConfig aligned to the resolved/clamped main window
- resolve_summarizer_context_window(): physical context window of the actual summarizer model (no 128K upward clamp)
- should_attempt_slice_history(): whether preflight overflow can be recovered via turn-safe chunking
- plan_turn_safe_slices(): partition history into turn/tool-pair-safe chunks within the summarizer's budget

[POS]
Sibling helper module for ``summarize_processor/processor.py`` keeping dual-window resolution
and turn-safe chunked summarization logic isolated, testable, and within the 500-line cap.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable
from dataclasses import dataclass, is_dataclass, replace
from typing import TYPE_CHECKING, Protocol

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

from myrm_agent_harness.core.config.model_identity import DEFAULT_MAX_CONTEXT_TOKENS
from myrm_agent_harness.core.message_origin import is_user_authored_human_message
from myrm_agent_harness.toolkits.llms.utils.model_utils import get_model_context_limit
from myrm_agent_harness.utils.token_estimation import estimate_messages_tokens

from ....infra.compactor_guard import (
    CompactorPreflightFence,
    CompactorSafetyVerdict,
    estimate_summary_output_margin,
)
from ....infra.runtime_window_clamp import apply_runtime_window_clamp
from ....infra.schemas import (
    MAIN_LLM_MAX_CONTEXT_TOKENS_METADATA_KEY,
    SUMMARIZER_MAX_CONTEXT_TOKENS_METADATA_KEY,
    ContextConfig,
    StructuredSummary,
)
from ....strategies.summary.summarizer import finalize_summarized_messages
from ....strategies.summary.summarizer.guard import (
    _AUX_CONTEXT_SAFETY_RATIO,
    _AUX_PROMPT_OVERHEAD,
)
from ....strategies.summary.summary_builder import extract_recent_messages
from ....strategies.summary.summary_parser import extract_existing_summary, is_summary_message
from ...base import ProcessorContext

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel

MAX_SLICE_CHUNKS = 24
_INCREMENTAL_MERGE_OVERHEAD_TOKENS = 2_000


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, (float, str)):
        try:
            parsed = int(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return parsed if parsed > 0 else None
    return None


def resolve_main_context_window(context: ProcessorContext, config: ContextConfig) -> int:
    """Resolve the physical context window of the main session LLM."""
    model_limit: int | None = None
    if context.llm is not None:
        try:
            model_limit = _positive_int(get_model_context_limit(context.llm))
        except Exception:
            model_limit = None

    raw = (
        _positive_int(context.metadata.get(MAIN_LLM_MAX_CONTEXT_TOKENS_METADATA_KEY))
        or _positive_int(context.metadata.get("llm_max_context_tokens"))
        or model_limit
        or _positive_int(getattr(config, "llm_max_context_tokens", None))
        or _positive_int(config.max_context_tokens)
        or DEFAULT_MAX_CONTEXT_TOKENS
    )
    return apply_runtime_window_clamp(raw, context.merged_context, context.llm)


def resolve_effective_main_config(context: ProcessorContext, config: ContextConfig) -> ContextConfig:
    """Return ``config`` aligned to the resolved (and runtime-clamped) main context window."""
    main_max_ctx = resolve_main_context_window(context, config)
    if not is_dataclass(config) or config.max_context_tokens == main_max_ctx:
        return config
    return replace(config, max_context_tokens=main_max_ctx)


def resolve_summarizer_context_window(
    context: ProcessorContext,
    config: ContextConfig,
    summarize_llm: BaseChatModel | None,
) -> int:
    """Resolve the physical context window of the actual ``summarize_llm``.

    Never forces declared ``<128K`` windows up to 128K, and never conflates a
    separate summarizer model's window with the main model's window.
    """
    summarizer_model_limit: int | None = None
    if summarize_llm is not None:
        try:
            summarizer_model_limit = _positive_int(get_model_context_limit(summarize_llm))
        except Exception:
            summarizer_model_limit = None

    same_as_main = summarize_llm is None or summarize_llm is context.llm
    if same_as_main:
        raw = (
            _positive_int(context.metadata.get(SUMMARIZER_MAX_CONTEXT_TOKENS_METADATA_KEY))
            or summarizer_model_limit
            or _positive_int(context.metadata.get("llm_max_context_tokens"))
            or _positive_int(context.metadata.get(MAIN_LLM_MAX_CONTEXT_TOKENS_METADATA_KEY))
            or _positive_int(getattr(config, "llm_max_context_tokens", None))
            or _positive_int(config.max_context_tokens)
            or DEFAULT_MAX_CONTEXT_TOKENS
        )
    else:
        # Separate summarizer model: never inherit the main session model's window.
        raw = (
            _positive_int(context.metadata.get(SUMMARIZER_MAX_CONTEXT_TOKENS_METADATA_KEY))
            or summarizer_model_limit
            or DEFAULT_MAX_CONTEXT_TOKENS
        )
    return apply_runtime_window_clamp(raw, context.merged_context, summarize_llm)


def should_attempt_slice_history(
    verdict: CompactorSafetyVerdict,
    *,
    messages_tokens: int,
    main_max_ctx: int,
) -> bool:
    """Decide whether an unsafe single-shot summary payload may recover via turn-safe slicing.

    - ``slice_history`` (0.85 < ratio <= 1.0): always attempt turn-safe slicing.
    - ``emergency_trim`` (ratio > 1.0): attempt turn-safe slicing only when the raw
      history still fits inside the main session window (e.g. 0.85-0.98 main load
      pushed above 1.0 by summary output headroom, or a 1M main session paired with
      a smaller 128K lite summarizer). True overflows beyond the main window fall
      straight back to deterministic fallback.
    """
    if verdict.action_recommended == "slice_history":
        return True
    if verdict.action_recommended == "emergency_trim":
        return messages_tokens <= main_max_ctx
    return False


@dataclass(frozen=True)
class SlicePlan:
    """Validated turn-safe chunks for iterative LLM summarization."""

    chunks: tuple[list[BaseMessage], ...]
    existing_summary: StructuredSummary | None


def _is_turn_start(msg: BaseMessage) -> bool:
    return is_user_authored_human_message(msg) and not is_summary_message(msg)


def _group_atomic_units(messages: list[BaseMessage]) -> list[list[BaseMessage]]:
    """Group messages into atomic units that never separate a tool_call from its ToolMessage(s)."""
    units: list[list[BaseMessage]] = []
    idx = 0
    total = len(messages)
    while idx < total:
        msg = messages[idx]
        if isinstance(msg, AIMessage) and msg.tool_calls:
            unit: list[BaseMessage] = [msg]
            idx += 1
            while idx < total and isinstance(messages[idx], ToolMessage):
                unit.append(messages[idx])
                idx += 1
            units.append(unit)
        else:
            units.append([msg])
            idx += 1
    return units


def _group_complete_turns(messages: list[BaseMessage]) -> list[list[BaseMessage]]:
    """Group messages by complete user turns (preserving tool pairs inside each turn)."""
    turns: list[list[BaseMessage]] = []
    current: list[BaseMessage] = []
    for msg in messages:
        if _is_turn_start(msg) and current:
            turns.append(current)
            current = [msg]
        else:
            current.append(msg)
    if current:
        turns.append(current)
    return turns


def _expand_oversized_turns(
    turns: list[list[BaseMessage]],
    chunk_token_budget: int,
) -> list[tuple[list[BaseMessage], int]] | None:
    """Keep whole turns intact when they fit; otherwise split only on tool-pair-safe boundaries.

    Returns ``(messages, estimated_tokens)`` pairs so the caller packs chunks without re-counting.
    """
    units: list[tuple[list[BaseMessage], int]] = []
    for turn in turns:
        turn_tokens = estimate_messages_tokens(turn)
        if turn_tokens <= chunk_token_budget:
            units.append((turn, turn_tokens))
            continue
        atomic = _group_atomic_units(turn)
        if len(atomic) <= 1:
            return None
        for sub_unit in atomic:
            sub_tokens = estimate_messages_tokens(sub_unit)
            if sub_tokens > chunk_token_budget:
                return None
            units.append((sub_unit, sub_tokens))
    return units


def plan_turn_safe_slices(
    messages: list[BaseMessage],
    *,
    config: ContextConfig,
    chunk_token_budget: int,
    output_margin_tokens: int = 0,
    max_chunks: int = MAX_SLICE_CHUNKS,
    main_max_context_tokens: int | None = None,
) -> SlicePlan | None:
    """Build a turn-safe, tool-pair-preserving chunk plan fitting ``chunk_token_budget``.

    Excludes the verbatim recent tail so the tail stays untouched (preserving active tool
    pairs and any signed thinking blocks) while older turns are summarized sequentially.
    Returns ``None`` when no safe slicing exists (e.g., indivisible oversized turn or budget <= 0).
    """
    if chunk_token_budget <= 0 or not messages:
        return None

    existing_summary = extract_existing_summary(messages)
    effective_main_ctx = main_max_context_tokens or config.max_context_tokens or DEFAULT_MAX_CONTEXT_TOKENS
    tail_budget = int(effective_main_ctx * getattr(config, "tail_budget_ratio", 0.20))
    recent = extract_recent_messages(messages, tail_budget)
    recent_ids = {id(m) for m in recent}

    candidates = [m for m in messages if id(m) not in recent_ids and not is_summary_message(m)]
    if not candidates:
        candidates = [m for m in messages if not is_summary_message(m)]
    if not candidates:
        return None

    # Reserve extra room for incremental merge JSON + prompt template when merging with an existing summary
    # or producing multiple chunks, keeping every chunk below the downstream aux guard ceiling.
    single_shot_tokens = estimate_messages_tokens(candidates)
    if existing_summary is None and single_shot_tokens <= chunk_token_budget:
        return SlicePlan(chunks=(candidates,), existing_summary=None)

    base_merge_reserve = (
        max(_INCREMENTAL_MERGE_OVERHEAD_TOKENS, output_margin_tokens + 1_000)
        if output_margin_tokens > 0
        else _INCREMENTAL_MERGE_OVERHEAD_TOKENS
    )
    merge_reserve = min(base_merge_reserve, chunk_token_budget // 3)
    effective_chunk_budget = chunk_token_budget - merge_reserve
    if effective_chunk_budget <= 0:
        return None
    if single_shot_tokens <= effective_chunk_budget:
        return SlicePlan(chunks=(candidates,), existing_summary=existing_summary)

    turns = _group_complete_turns(candidates)
    units = _expand_oversized_turns(turns, effective_chunk_budget)
    if not units:
        return None

    chunks: list[list[BaseMessage]] = []
    current_chunk: list[BaseMessage] = []
    current_tokens = 0

    for unit, unit_tokens in units:
        if unit_tokens > effective_chunk_budget:
            return None
        if current_chunk and current_tokens + unit_tokens > effective_chunk_budget:
            chunks.append(current_chunk)
            current_chunk = list(unit)
            current_tokens = unit_tokens
        else:
            current_chunk.extend(unit)
            current_tokens += unit_tokens

    if current_chunk:
        chunks.append(current_chunk)

    if not chunks or len(chunks) > max_chunks:
        return None

    return SlicePlan(chunks=tuple(chunks), existing_summary=existing_summary)


class GuardedSummarizeFn(Protocol):
    def __call__(
        self,
        messages: list[BaseMessage],
        llm: object,
        chat_id: str | None,
        config: ContextConfig,
        focus_topic: str,
        pre_compact_message: BaseMessage | None,
        runnable_config: object | None = None,
        *,
        existing_summary: StructuredSummary | None = None,
        chunk_only: bool = False,
        summarizer_max_context_tokens: int | None = None,
    ) -> Awaitable[tuple[list[BaseMessage], StructuredSummary]]: ...


async def run_sliced_summarize(
    plan: SlicePlan,
    *,
    context: ProcessorContext,
    summarize_llm: BaseChatModel,
    config: ContextConfig,
    focus_topic: str,
    pre_compact_message: BaseMessage | None,
    runnable_config: object | None,
    guarded_summarize_fn: GuardedSummarizeFn,
) -> StructuredSummary:
    """Summarize each turn-safe chunk sequentially, then finalize once on the full conversation."""
    start_monotonic = time.monotonic()
    original_tokens = estimate_messages_tokens(context.messages)
    summarizer_max_ctx = resolve_summarizer_context_window(context, config, summarize_llm)

    running_summary = plan.existing_summary
    for chunk in plan.chunks:
        _, running_summary = await guarded_summarize_fn(
            messages=chunk,
            llm=summarize_llm,
            chat_id=context.chat_id,
            config=config,
            focus_topic=focus_topic,
            pre_compact_message=pre_compact_message,
            runnable_config=runnable_config,
            existing_summary=running_summary,
            chunk_only=True,
            summarizer_max_context_tokens=summarizer_max_ctx,
        )

    assert running_summary is not None
    effective_config = resolve_effective_main_config(context, config)
    context.messages, finalized_summary = finalize_summarized_messages(
        context.messages,
        running_summary,
        chat_id=context.chat_id,
        config=effective_config,
        pre_compact_message=pre_compact_message,
        original_tokens=original_tokens,
        is_incremental=plan.existing_summary is not None,
        start_monotonic=start_monotonic,
    )
    context.metadata["summarize_slice_chunks"] = len(plan.chunks)
    return finalized_summary


def evaluate_summarize_preflight(
    context: ProcessorContext,
    config: ContextConfig,
    summarize_llm: BaseChatModel | None,
    *,
    messages_tokens: int,
    safe_watermark_ratio: float = 0.85,
) -> tuple[CompactorSafetyVerdict, SlicePlan | None]:
    """Run CompactorPreflightFence on the summarizer's physical window and plan turn-safe slices if needed."""
    fence = CompactorPreflightFence(safe_watermark_ratio=safe_watermark_ratio)
    main_max_ctx = resolve_main_context_window(context, config)
    summarizer_max_ctx = resolve_summarizer_context_window(context, config, summarize_llm)
    skills_tokens = _positive_int(context.metadata.get("loaded_skills_tokens")) or 0
    tool_overhead = _positive_int(context.metadata.get("summarizer_tool_overhead_tokens")) or 0
    output_margin = estimate_summary_output_margin(messages_tokens, summarizer_max_ctx)

    verdict = fence.evaluate_safety(
        messages_tokens=messages_tokens,
        loaded_skills_tokens=skills_tokens,
        prompt_overhead=1000,
        max_context_tokens=summarizer_max_ctx,
        output_margin_tokens=output_margin,
        tool_overhead_tokens=tool_overhead,
    )
    aux_guard_budget = max(0, int(summarizer_max_ctx * _AUX_CONTEXT_SAFETY_RATIO) - _AUX_PROMPT_OVERHEAD)
    unified_input_budget = min(verdict.safe_input_budget, aux_guard_budget)

    if verdict.is_safe and messages_tokens <= aux_guard_budget:
        return verdict, None

    effective_verdict = (
        CompactorSafetyVerdict(
            is_safe=False,
            total_estimated_tokens=verdict.total_estimated_tokens,
            max_context_tokens=verdict.max_context_tokens,
            utilization_ratio=verdict.utilization_ratio,
            action_recommended="slice_history",
            safe_input_budget=unified_input_budget,
        )
        if verdict.is_safe
        else CompactorSafetyVerdict(
            is_safe=False,
            total_estimated_tokens=verdict.total_estimated_tokens,
            max_context_tokens=verdict.max_context_tokens,
            utilization_ratio=verdict.utilization_ratio,
            action_recommended=verdict.action_recommended,
            safe_input_budget=unified_input_budget,
        )
    )

    if should_attempt_slice_history(effective_verdict, messages_tokens=messages_tokens, main_max_ctx=main_max_ctx):
        plan = plan_turn_safe_slices(
            context.messages,
            config=config,
            chunk_token_budget=unified_input_budget,
            output_margin_tokens=output_margin,
            main_max_context_tokens=main_max_ctx,
        )
        return effective_verdict, plan
    return effective_verdict, None


__all__ = [
    "MAX_SLICE_CHUNKS",
    "GuardedSummarizeFn",
    "SlicePlan",
    "evaluate_summarize_preflight",
    "plan_turn_safe_slices",
    "resolve_effective_main_config",
    "resolve_main_context_window",
    "resolve_summarizer_context_window",
    "run_sliced_summarize",
    "should_attempt_slice_history",
]
