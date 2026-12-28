"""Context pipeline middleware.

 Self-update reminder: once this file is updated, also update:
1. agent/context_management/PROMPT_CACHE_PRACTICE.md §5 Pipeline

Unified Pipeline architecture for context management (filter, compress, Session Notes,
summarize, explicit cache). Supports summary persistence callback: after the Pipeline
produces a StructuredSummary, the on_summary_persist callback asynchronously notifies
the business layer for DB persistence.

Capabilities:
- Filter: large tool result truncation + smart preview (in-memory)
- Cache TTL prune / Compress: old tool results are trimmed or offloaded before
  compaction (Manus "lossy but traceable" principle)
- Session Notes: real-time structured notes, zero-API-call compression substitute;
  DB persistence + lazy loading
- Summarize: structured summary for oversized contexts (irreversible, Session Notes fallback)
- Explicit Cache: inject cache_control markers for Claude (auto-detected)
- Summary persistence bridge: passes summaries to business layer via SummaryPersistCallback
- Archive checkpoint bridge: optional `ArchiveCheckpointStore` + notifier wired into `ArchiveSummaryService`

Usage:
    from myrm_agent_harness.agent.middlewares import create_context_pipeline_middleware

    agent = SkillAgent(
        llm=llm,
        middlewares=[create_context_pipeline_middleware(llm, on_summary_persist=my_callback)])

[INPUT]
- agent.context_management.archive_checkpoint::ArchiveSummaryService, ArchiveCheckpointStore (POS: Lite-LLM archive summary checkpoints for pruned tool outputs.)
- agent.context_management.infra.internal_run_scope::internal_run_scope (POS: keeps the model calls of the work it encloses out of the run's messages stream)
- agent.context_management.infra.runtime_window_clamp::apply_runtime_window_clamp / get_runtime_clamped_window / resolve_llm_route_key (POS: run-scoped route-specific downward window clamp)
- toolkits.llms.utils.model_utils::get_model_context_limit (POS: model physical window introspection for dual main/summarizer window propagation)
- agent.context_management.pipeline::ContextPipeline (POS: pipeline engine: runs the processor chain in order, one chain-of-responsibility step per processor)
- agent.context_management.strategies.session_notes.updater::NotesLoadCallback (POS: Session Notes callback)
- middlewares.context_pipeline.context_pipeline_helpers::* (POS: Helper layer for context pipeline middleware. Keeps request metadata parsing and tool schema stable canonicalization separate from middleware orchestration.)
- middlewares.context_pipeline.wire_probe::open_wire_probe (POS: one calibration sample per turn, the local token estimate next to the provider's count)
- core.message_origin::count_user_authored_messages (POS: Message-provenance primitives shared by the approval, security, memory-context and context-management layers.)

[OUTPUT]
- create_context_pipeline_middleware: Context pipeline middleware factory

[POS]
Provides create_context_pipeline_middleware.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, cast

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AnyMessage, BaseMessage
from langchain_core.runnables import RunnableBinding

from myrm_agent_harness.core.config.model_identity import DEFAULT_MAX_CONTEXT_TOKENS

if TYPE_CHECKING:
    from myrm_agent_harness.agent.context_management.archive_checkpoint.store import (
        ArchiveCheckpointStore,
    )
    from myrm_agent_harness.agent.context_management.archive_checkpoint.summary_service import (
        ArchiveCheckpointNotifier,
        ArchiveSummaryService,
    )

from myrm_agent_harness.agent.context_management.context import (
    extract_context_from_request,
)
from myrm_agent_harness.agent.context_management.infra.cache_break_detector import (
    get_cache_break_detector,
)
from myrm_agent_harness.agent.context_management.infra.cache_metrics_collector import (
    clear_pending_explicit_cache_snapshot,
)
from myrm_agent_harness.agent.context_management.infra.cache_policy import (
    resolve_cache_ttl_prune_policy,
)
from myrm_agent_harness.agent.context_management.infra.internal_run_scope import internal_run_scope
from myrm_agent_harness.agent.context_management.infra.runtime_window_clamp import (
    apply_runtime_window_clamp,
    get_runtime_clamped_window,
    resolve_llm_route_key,
)
from myrm_agent_harness.agent.context_management.infra.schemas import (
    MAIN_LLM_MAX_CONTEXT_TOKENS_METADATA_KEY,
    SUMMARIZER_MAX_CONTEXT_TOKENS_METADATA_KEY,
    CacheTtlPruneConfig,
    ContextCompressEvictionCallback,
    ContextCompressOffloadCallback,
    ContextPreCompactCallback,
    ContextSnapshotCallback,
    SummaryPersistCallback,
)
from myrm_agent_harness.agent.context_management.infra.session_lock import (
    acquire_context_lock,
)
from myrm_agent_harness.agent.context_management.pipeline import (
    ContextPipeline,
    ProcessorContext,
    build_default_processors,
)
from myrm_agent_harness.agent.context_management.pipeline.processors.media_resolver import (
    FileContentReader,
)
from myrm_agent_harness.agent.context_management.strategies.compactor.integrity_guard import (
    ensure_tool_pair_integrity,
)
from myrm_agent_harness.agent.context_management.strategies.session_notes.updater import (
    NotesLoadCallback,
    NotesPersistCallback,
    SessionNotesManager,
)
from myrm_agent_harness.agent.context_management.tracking.task_metrics import (
    get_or_create_task_metrics,
)
from myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_helpers import (
    count_tool_calls,
    emit_pruning_events,
    estimate_request_tokens,
    extract_compression_intent,
    extract_last_message_db_id,
    extract_tool_names_and_schemas,
    resolve_cache_usage_feedback,
    resolve_context_budget_metadata,
    safe_persist_summary,
)
from myrm_agent_harness.agent.middlewares.context_pipeline.wire_probe import open_wire_probe
from myrm_agent_harness.core.message_origin import count_user_authored_messages
from myrm_agent_harness.toolkits.llms.utils.model_utils import get_model_context_limit
from myrm_agent_harness.utils.logger_utils import get_agent_logger

logger = get_agent_logger(__name__)


def _unwrap_bound_model(model: object) -> object:
    """Peel real RunnableBinding layers without triggering dynamic proxy attributes."""
    current = model
    seen: set[int] = set()
    for _ in range(8):
        if id(current) in seen:
            break
        seen.add(id(current))
        if isinstance(current, RunnableBinding):
            current = current.bound
            continue
        try:
            raw_dict = vars(current)
        except TypeError:
            break
        if "bound" in raw_dict and raw_dict["bound"] is not None:
            current = raw_dict["bound"]
            continue
        break
    return current


def create_context_pipeline_middleware(
    llm: BaseChatModel,
    user_id: str = "unknown",
    pipeline: ContextPipeline | None = None,
    tool_result_evict_threshold: int = 5000,
    compress_min_save: int = 3000,
    keep_recent_calls: int = 5,
    tail_budget_ratio: float = 0.20,
    on_summary_persist: SummaryPersistCallback | None = None,
    on_compress_offload: ContextCompressOffloadCallback | None = None,
    on_compress_eviction: ContextCompressEvictionCallback | None = None,
    on_context_snapshot: ContextSnapshotCallback | None = None,
    on_pre_compact: ContextPreCompactCallback | None = None,
    summarizer_llm: BaseChatModel | None = None,
    archive_checkpoint_store: ArchiveCheckpointStore | None = None,
    on_archive_checkpoint: ArchiveCheckpointNotifier | None = None,
    session_notes_llm: BaseChatModel | None = None,
    on_notes_persist: NotesPersistCallback | None = None,
    on_notes_load: NotesLoadCallback | None = None,
    budget_pressure_fn: Callable[[], bool] | None = None,
    time_decay_half_life_days: float | None = None,
    cache_ttl_prune_config: CacheTtlPruneConfig | None = None,
    enable_active_tool_prune: bool = True,
    active_prune_threshold_tokens: int = 2048,
    file_content_reader: FileContentReader | None = None,
) -> AgentMiddleware:
    """Create the context pipeline middleware.

    Capabilities:
    1. Context management (filter, compress, Session Notes, summarize, explicit cache)
    2. Built-in file_read_tool (provided via get_tools attribute)
    3. Summary persistence bridge (via on_summary_persist callback)
    4. Session Notes DB persistence (via on_notes_persist / on_notes_load callbacks)
    5. Eco mode signal injection (via budget_pressure_fn callback)

    Args:
        llm: The model that answers the request. Its identity (model name, endpoint, wire protocol) drives
             cache markers and thinking-block handling; it is also the default for ``summarizer_llm``.
        summarizer_llm: Auxiliary model for summary calls (optional, defaults to ``llm``)
        pipeline: Custom pipeline (optional)
        tool_result_evict_threshold: Tool result eviction threshold (default 5000 tokens)
        compress_min_save: Minimum compression savings threshold (default 3000 tokens)
        keep_recent_calls: Tool-call groups kept in full format (default 5): results the model has not read yet first,
                           then the highest-priority read ones
        on_summary_persist: Summary persistence callback (optional). Without it the pipeline
                           works in-memory only; with it summaries are async-written to DB.
        on_compress_offload: Tool result offload callback for cache pruning and compression (recommended).
                            Business layer implements via CodeExecutor, following the
                            "lossy but traceable" principle.
        on_context_snapshot: Pre-compression full message snapshot callback (optional).
                            Serializes complete conversation to sanitized+gzip JSONL for audit.
        session_notes_llm: Lightweight LLM for Session Notes background updates (optional).
                          When provided, enables Session Notes (real-time notes + zero-API compression).
                          Recommend a cheap model (e.g. GPT-4o-mini / Claude Haiku).
        on_notes_persist: Session Notes persistence callback (optional). Async-writes after each update.
        on_notes_load: Session Notes load callback (optional). Lazy-loads from DB on first call.
        budget_pressure_fn: Budget pressure detection callback (optional). When True,
                           activates Eco mode — CompressProcessor triggers earlier and reduces
                           keep_recent_calls. Business layer injects; framework is budget-agnostic.

    Returns:
        Middleware function (with get_tools and session_notes_manager attributes)
    """
    _pipelines: dict[tuple[int | None, str, float | None], ContextPipeline] = {}
    _custom_pipeline = pipeline
    _notes_loaded = False
    _last_successful_call_time: float = 0.0
    _summary_persist_tasks: set[asyncio.Task[None]] = set()

    _notes_manager: SessionNotesManager | None = None
    if session_notes_llm is not None:
        _notes_manager = SessionNotesManager(llm=session_notes_llm, on_persist=on_notes_persist)

    def _get_or_create_pipeline(
        max_context_tokens: int | None,
        model_name: str,
        compress_start_ratio: float | None = None,
    ) -> ContextPipeline:
        if _custom_pipeline:
            return _custom_pipeline

        key = (max_context_tokens, model_name, compress_start_ratio)
        if key not in _pipelines:
            actual_max_tokens = max_context_tokens or DEFAULT_MAX_CONTEXT_TOKENS
            cache_policy = resolve_cache_ttl_prune_policy(
                model_name,
                override=cache_ttl_prune_config,
            )
            archive_summary_service: ArchiveSummaryService | None = None
            if archive_checkpoint_store is not None:
                from myrm_agent_harness.agent.context_management.archive_checkpoint.summary_service import (
                    ArchiveSummaryService,
                )

                archive_summary_service = ArchiveSummaryService(
                    config=cache_policy.config,
                    store=archive_checkpoint_store,
                    on_checkpoint=on_archive_checkpoint,
                )

            processors = build_default_processors(
                max_context_tokens=actual_max_tokens,
                compress_start_ratio=compress_start_ratio,
                tool_result_evict_threshold=tool_result_evict_threshold,
                compress_min_save=compress_min_save,
                keep_recent_calls=keep_recent_calls,
                tail_budget_ratio=tail_budget_ratio,
                on_compress_offload=on_compress_offload,
                on_compress_eviction=on_compress_eviction,
                on_context_snapshot=on_context_snapshot,
                on_pre_compact=on_pre_compact,
                archive_summary_service=archive_summary_service,
                session_notes_manager=_notes_manager,
                time_decay_half_life_days=time_decay_half_life_days,
                cache_ttl_prune_config=cache_policy.config,
                active_prune_threshold_tokens=active_prune_threshold_tokens,
                file_content_reader=file_content_reader,
            )

            _pipelines[key] = ContextPipeline(processors)
            notes_status = "enabled" if _notes_manager else "disabled"
            if max_context_tokens:
                logger.info(
                    "Created dynamic pipeline: max_context_tokens=%d, session_notes=%s, cache_policy=%s",
                    max_context_tokens,
                    notes_status,
                    cache_policy.model_family,
                )
            else:
                logger.warning(
                    "Context window unknown for model=%s; falling back to default_max_context_tokens=%d "
                    "(source=default_fallback, session_notes=%s, cache_policy=%s)",
                    model_name or "<unknown>",
                    actual_max_tokens,
                    notes_status,
                    cache_policy.model_family,
                )

        return _pipelines[key]

    class ContextPipelineMiddleware(AgentMiddleware):
        """Pipeline middleware (Session Notes + summary persistence bridge)."""

        @property
        def name(self) -> str:
            return "context_pipeline_middleware"

        session_notes_manager = _notes_manager

        def get_tools(self) -> list[object]:
            from myrm_agent_harness.agent.meta_tools import create_file_read_tool

            file_read_tool = create_file_read_tool(skills=[])
            logger.info("file_read_tool provided by context pipeline middleware")
            return [file_read_tool]

        async def awrap_model_call(
            self,
            request: ModelRequest,
            handler: Callable[[ModelRequest], Awaitable[ModelResponse]],
        ) -> ModelResponse:
            nonlocal _notes_loaded, _last_successful_call_time

            messages = cast(list[BaseMessage], list(request.messages))

            chat_id, max_context_tokens, compress_start_ratio = extract_context_from_request(request)

            runtime_context = getattr(request.runtime, "context", {}) if hasattr(request, "runtime") else {}
            merged_ctx = runtime_context if isinstance(runtime_context, dict) else {}

            raw_req_model = getattr(request, "model", None)
            unwrapped_req_model = _unwrap_bound_model(raw_req_model) if raw_req_model is not None else None
            active_llm: BaseChatModel = (
                cast(BaseChatModel, unwrapped_req_model) if unwrapped_req_model is not None else llm
            )
            switched_model = resolve_llm_route_key(active_llm) != resolve_llm_route_key(llm)

            model_limit: int | None = None
            try:
                model_limit = get_model_context_limit(active_llm)
            except Exception:
                model_limit = None
            base_effective_tokens = model_limit if switched_model else max_context_tokens
            clamped_main = get_runtime_clamped_window(merged_ctx, active_llm)
            effective_max_tokens = base_effective_tokens
            if clamped_main is not None:
                base_main = base_effective_tokens or model_limit or DEFAULT_MAX_CONTEXT_TOKENS
                if clamped_main < base_main:
                    effective_max_tokens = clamped_main

            model_name = getattr(active_llm, "model", None) or getattr(active_llm, "model_name", "")
            model_name_str = str(model_name)
            current_pipeline = _get_or_create_pipeline(effective_max_tokens, model_name_str, compress_start_ratio)
            turn_count = count_user_authored_messages(messages)
            budget_metadata = resolve_context_budget_metadata(request)
            request_tokens = estimate_request_tokens(messages, budget_metadata)
            total_tokens = request_tokens.total
            metrics = get_or_create_task_metrics(chat_id)
            if metrics is not None:
                metrics.add_input_tokens(total_tokens)

            last_message_db_id = extract_last_message_db_id(request)

            if _notes_manager is not None:
                if not _notes_loaded and on_notes_load is not None:
                    _notes_loaded = True
                    try:
                        notes_json = await on_notes_load()
                        if notes_json:
                            _notes_manager.load_from_json(notes_json)
                    except Exception as exc:
                        logger.warning(
                            "[SessionNotes] DB load failed: %s: %s",
                            type(exc).__name__,
                            exc,
                        )

                total_tool_calls = count_tool_calls(messages)
                await _notes_manager.maybe_trigger_update(messages, total_tokens, total_tool_calls)

            async with acquire_context_lock(chat_id):
                clear_pending_explicit_cache_snapshot()
                is_resume = merged_ctx.get("is_resume", False)

            # Context overflow check for Resume (prevent cache-breaking retry)
            if is_resume and effective_max_tokens is not None and total_tokens > effective_max_tokens:
                logger.error(
                    "[Resume] Context overflow detected: %d / %d tokens. "
                    "Cannot resume without breaking Prompt Cache. "
                    "Consider clearing conversation history or enabling offload.",
                    total_tokens,
                    effective_max_tokens,
                )
                raise ValueError(
                    f"Resume failed: context overflow ({total_tokens}/{effective_max_tokens} tokens). "
                    f"History too large to resume without compression."
                )

            # Eco mode: query business layer for budget pressure
            eco_mode = False
            if budget_pressure_fn is not None:
                try:
                    eco_mode = budget_pressure_fn()
                except Exception as exc:
                    logger.debug("budget_pressure_fn failed (non-blocking): %s", exc)

            active_summarizer = summarizer_llm or active_llm
            main_physical_window = apply_runtime_window_clamp(
                effective_max_tokens or model_limit or DEFAULT_MAX_CONTEXT_TOKENS,
                merged_ctx,
                active_llm,
            )
            summarizer_limit: int | None = None
            try:
                summarizer_limit = get_model_context_limit(active_summarizer)
            except Exception:
                summarizer_limit = None
            summarizer_base_window = summarizer_limit or (
                main_physical_window if active_summarizer is active_llm else DEFAULT_MAX_CONTEXT_TOKENS
            )
            summarizer_physical_window = apply_runtime_window_clamp(
                summarizer_base_window,
                merged_ctx,
                active_summarizer,
            )

            context = ProcessorContext(
                messages=messages,
                user_query="",
                user_id=merged_ctx.get("user_id"),
                chat_id=chat_id,
                llm=active_llm,
                summarizer_llm=active_summarizer,
                is_resume=is_resume,
                merged_context=merged_ctx,
                metadata={
                    "model_name": model_name,
                    "base_url": getattr(active_llm, "api_base", "") or "",
                    MAIN_LLM_MAX_CONTEXT_TOKENS_METADATA_KEY: main_physical_window,
                    SUMMARIZER_MAX_CONTEXT_TOKENS_METADATA_KEY: summarizer_physical_window,
                    "turn_count": turn_count,
                    "last_message_db_id": last_message_db_id,
                    "compression_intent": extract_compression_intent(merged_ctx),
                    "eco_mode": eco_mode,
                    "supports_vision": merged_ctx.get("supports_vision", True),
                    "vision_fallback_model_cfg": merged_ctx.get("vision_fallback_model_cfg"),
                    "vision_fallback_model_cfgs": merged_ctx.get("vision_fallback_model_cfgs"),
                    "file_content_reader": merged_ctx.get("file_content_reader") or file_content_reader,
                    "last_activity_time": _last_successful_call_time or None,
                    "cache_usage_feedback": resolve_cache_usage_feedback(merged_ctx),
                    "runnable_config": getattr(request, "config", None),
                    "enable_active_tool_prune": enable_active_tool_prune,
                    **budget_metadata,
                },
            )

            # The pipeline runs inside the model node, so a model call it makes (a summary, an archive checkpoint, or
            # one a host callback starts, such as a memory extraction from evicted tool results) would stream to the
            # user as part of the answer. Only the call below answers the request.
            with internal_run_scope():
                result = await current_pipeline.process(context)
            guarded_messages = ensure_tool_pair_integrity(result.messages)
            if guarded_messages is not result.messages:
                result.messages = guarded_messages
                result.operations.append("integrity_guard")

            await emit_pruning_events(result, request)

            request_changed = result.tokens_saved > 0 or result.messages is not messages
            if request_changed:
                request = request.override(messages=cast(list[AnyMessage], result.messages))

            detector = get_cache_break_detector()
            if detector is not None:
                detector.record_prompt_state(
                    messages=result.messages,
                    model=str(model_name),
                    tool_names_and_schemas=extract_tool_names_and_schemas(request),
                )

            if on_summary_persist is not None and result.structured_summary is not None and chat_id:
                persist_task = asyncio.create_task(safe_persist_summary(on_summary_persist, chat_id, result))
                _summary_persist_tasks.add(persist_task)
                persist_task.add_done_callback(_summary_persist_tasks.discard)

            wire_probe = open_wire_probe(request, request_tokens, messages_unchanged=not request_changed)
            response = await handler(request)
            if wire_probe is not None:
                wire_probe.close()
            _last_successful_call_time = time.time()
            return response

    return ContextPipelineMiddleware()
