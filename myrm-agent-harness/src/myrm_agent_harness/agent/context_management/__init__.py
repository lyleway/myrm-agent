"""Context management module.

提供上下文过滤、压缩、摘要等功能，用于管理 Agent 的上下文窗口。

核心组件：
1. infra: 共享 schema、预算与保留策略、会话锁、归档引用、缓存策略
2. strategies: 三层降载策略与辅助策略
   - filter / filters: 大型工具结果过滤（结构化数据用 StructuralFilter 提取结构，其余用 HeadTailFilter 保留首尾行，均不调用 LLM）
   - compactor / compression: 去重、按优先级紧凑化旧工具结果、智能回退与防抖保护
   - summary: 结构化摘要（最后手段）
   - session_notes / reasoning: 会话笔记与推理锚点
3. pipeline: 有序处理器链
   - ContextPipeline: 管道引擎
   - 统一 builder: build_default_processors / create_default_pipeline（处理器清单见 pipeline/processors/_ARCH.md）
4. tracking: 工件追踪与任务指标
5. archive_checkpoint / pre_compact_service / preheat: 归档摘要、压缩前召回、前缀缓存预热

设计理念：
- 过滤 (Filtering) 是立即的：大结果截断 + 确定性预览
- 压缩 (Compression)：确定性规则，不调用 LLM；原文经 ContextCompressOffloadCallback 落盘后，旧工具结果再紧凑化为标识符 + 元信息存根（有损但可追溯）
  - 工具特定模板（保留标识符和元信息）
  - 最小清理保护（避免小清理破坏 Prompt Cache）
- 摘要 (Summarization) 是不可逆的：原始消息结构被替换，无法恢复
- 保留名额内的工具调用保持完整格式，作为 few-shot 示例（模型还没读过的结果先占名额，其余按优先级）
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.context_management.context import AgentContext
    from myrm_agent_harness.agent.context_management.eviction_marks import (
        IMMUNE_MARKS,
        EvictionMark,
        get_message_marks,
        has_message_marks,
        is_eviction_immune,
        with_message_marks,
    )
    from myrm_agent_harness.agent.context_management.infra.archive_reference import ContextArchiveReference
    from myrm_agent_harness.agent.context_management.infra.cache_policy import (
        CacheTtlPrunePolicy,
        resolve_cache_ttl_prune_policy,
    )
    from myrm_agent_harness.agent.context_management.infra.schemas import (
        DEFAULT_BUSINESS_PROTECTED_TOOLS,
        DEFAULT_CONTEXT_CONFIG,
        DEFAULT_SOFT_ONLY_TOOLS,
        TOOL_PROTECTION_CONFIG,
        CacheUsageFeedback,
        CompactToolCall,
        CompressionIntent,
        ContextCompressOffloadCallback,
        ContextConfig,
        ContextOffloadResult,
        ContextSnapshotCallback,
        StructuredSummary,
        ToolProtectionConfig,
        ToolPruneMode,
    )
    from myrm_agent_harness.agent.context_management.infra.session_lock import (
        acquire_context_lock,
        clear_all_locks,
        get_active_session_count,
        get_current_chat_id,
        get_locked_session_count,
        get_session_lock,
        reset_current_chat_id,
        set_current_chat_id,
    )
    from myrm_agent_harness.agent.context_management.pipeline import (
        BaseProcessor,
        CompressProcessor,
        ContextPipeline,
        ExplicitCacheProcessor,
        FilterProcessor,
        ProcessorContext,
        ReasoningAnchorProcessor,
        SessionNotesProcessor,
        SummarizeProcessor,
        ThinkingBlockCleaner,
        build_default_processors,
        create_default_pipeline,
    )
    from myrm_agent_harness.agent.context_management.strategies.compactor.compact_rules import COMPACT_RULES
    from myrm_agent_harness.agent.context_management.strategies.compactor.compactor import (
        compress_messages_async,
        compress_tool_message_async,
    )
    from myrm_agent_harness.agent.context_management.strategies.filter import (
        FILTER_TOKEN_THRESHOLD,
        FilteredResult,
        create_filtered_result,
        format_filtered_message,
        should_filter,
    )
    from myrm_agent_harness.agent.context_management.strategies.filters import (
        BaseFilter,
        FilterContext,
        FilterResult,
        StructuralFilter,
    )
    from myrm_agent_harness.agent.context_management.strategies.filters.base import (
        STRUCTURAL_CONTENT_TYPES,
        detect_content_type,
    )
    from myrm_agent_harness.agent.context_management.strategies.summary.summarizer import (
        generate_structured_summary,
        should_summarize,
    )
    from myrm_agent_harness.agent.context_management.title_recovery import (
        InvalidGeneratedTitleRecoverySuite,
        InvalidTitleReason,
        InvalidTitleTaxonomy,
        ProvisionalTitleRetryGate,
        TitleRecoveryConfig,
        TitleRecoveryState,
        TitleRecoveryVerdict,
        TitleValidationResult,
    )
    from myrm_agent_harness.agent.context_management.tracking.artifact_tracker import (
        ArtifactAction,
        ArtifactRecord,
        ArtifactTracker,
        clear_artifact_tracker,
        create_artifact_tracker,
        get_all_active_trackers,
        get_artifact_tracker,
        get_or_create_artifact_tracker,
    )
    from myrm_agent_harness.agent.context_management.tracking.task_metrics import (
        ArchiveRestoreBlockEvent,
        CompressionEvent,
        RefetchEvent,
        TaskMetrics,
        clear_task_metrics,
        create_task_metrics,
        get_all_active_metrics,
        get_or_create_task_metrics,
        get_task_metrics,
        record_archive_refetch_for_path,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "COMPACT_RULES": ("myrm_agent_harness.agent.context_management.strategies.compactor.compact_rules", "COMPACT_RULES"),
    "DEFAULT_BUSINESS_PROTECTED_TOOLS": ("myrm_agent_harness.agent.context_management.infra.schemas", "DEFAULT_BUSINESS_PROTECTED_TOOLS"),
    "DEFAULT_CONTEXT_CONFIG": ("myrm_agent_harness.agent.context_management.infra.schemas", "DEFAULT_CONTEXT_CONFIG"),
    "DEFAULT_SOFT_ONLY_TOOLS": ("myrm_agent_harness.agent.context_management.infra.schemas", "DEFAULT_SOFT_ONLY_TOOLS"),
    "FILTER_TOKEN_THRESHOLD": ("myrm_agent_harness.agent.context_management.strategies.filter", "FILTER_TOKEN_THRESHOLD"),
    "STRUCTURAL_CONTENT_TYPES": ("myrm_agent_harness.agent.context_management.strategies.filters.base", "STRUCTURAL_CONTENT_TYPES"),
    "TOOL_PROTECTION_CONFIG": ("myrm_agent_harness.agent.context_management.infra.schemas", "TOOL_PROTECTION_CONFIG"),
    "AgentContext": ("myrm_agent_harness.agent.context_management.context", "AgentContext"),
    "ArchiveRestoreBlockEvent": ("myrm_agent_harness.agent.context_management.tracking.task_metrics", "ArchiveRestoreBlockEvent"),
    "ArtifactAction": ("myrm_agent_harness.agent.context_management.tracking.artifact_tracker", "ArtifactAction"),
    "ArtifactRecord": ("myrm_agent_harness.agent.context_management.tracking.artifact_tracker", "ArtifactRecord"),
    "ArtifactTracker": ("myrm_agent_harness.agent.context_management.tracking.artifact_tracker", "ArtifactTracker"),
    "BaseFilter": ("myrm_agent_harness.agent.context_management.strategies.filters", "BaseFilter"),
    "BaseProcessor": ("myrm_agent_harness.agent.context_management.pipeline", "BaseProcessor"),
    "CacheTtlPrunePolicy": ("myrm_agent_harness.agent.context_management.infra.cache_policy", "CacheTtlPrunePolicy"),
    "CacheUsageFeedback": ("myrm_agent_harness.agent.context_management.infra.schemas", "CacheUsageFeedback"),
    "CompactToolCall": ("myrm_agent_harness.agent.context_management.infra.schemas", "CompactToolCall"),
    "CompressProcessor": ("myrm_agent_harness.agent.context_management.pipeline", "CompressProcessor"),
    "CompressionEvent": ("myrm_agent_harness.agent.context_management.tracking.task_metrics", "CompressionEvent"),
    "CompressionIntent": ("myrm_agent_harness.agent.context_management.infra.schemas", "CompressionIntent"),
    "ContextArchiveReference": ("myrm_agent_harness.agent.context_management.infra.archive_reference", "ContextArchiveReference"),
    "ContextCompressOffloadCallback": ("myrm_agent_harness.agent.context_management.infra.schemas", "ContextCompressOffloadCallback"),
    "ContextConfig": ("myrm_agent_harness.agent.context_management.infra.schemas", "ContextConfig"),
    "ContextOffloadResult": ("myrm_agent_harness.agent.context_management.infra.schemas", "ContextOffloadResult"),
    "ContextPipeline": ("myrm_agent_harness.agent.context_management.pipeline", "ContextPipeline"),
    "ContextSnapshotCallback": ("myrm_agent_harness.agent.context_management.infra.schemas", "ContextSnapshotCallback"),
    "ExplicitCacheProcessor": ("myrm_agent_harness.agent.context_management.pipeline", "ExplicitCacheProcessor"),
    "FilterContext": ("myrm_agent_harness.agent.context_management.strategies.filters", "FilterContext"),
    "FilterProcessor": ("myrm_agent_harness.agent.context_management.pipeline", "FilterProcessor"),
    "FilterResult": ("myrm_agent_harness.agent.context_management.strategies.filters", "FilterResult"),
    "FilteredResult": ("myrm_agent_harness.agent.context_management.strategies.filter", "FilteredResult"),
    "IMMUNE_MARKS": ("myrm_agent_harness.agent.context_management.eviction_marks", "IMMUNE_MARKS"),
    "ProcessorContext": ("myrm_agent_harness.agent.context_management.pipeline", "ProcessorContext"),
    "ReasoningAnchorProcessor": ("myrm_agent_harness.agent.context_management.pipeline", "ReasoningAnchorProcessor"),
    "RefetchEvent": ("myrm_agent_harness.agent.context_management.tracking.task_metrics", "RefetchEvent"),
    "SessionNotesProcessor": ("myrm_agent_harness.agent.context_management.pipeline", "SessionNotesProcessor"),
    "StructuralFilter": ("myrm_agent_harness.agent.context_management.strategies.filters", "StructuralFilter"),
    "StructuredSummary": ("myrm_agent_harness.agent.context_management.infra.schemas", "StructuredSummary"),
    "SummarizeProcessor": ("myrm_agent_harness.agent.context_management.pipeline", "SummarizeProcessor"),
    "TaskMetrics": ("myrm_agent_harness.agent.context_management.tracking.task_metrics", "TaskMetrics"),
    "ThinkingBlockCleaner": ("myrm_agent_harness.agent.context_management.pipeline", "ThinkingBlockCleaner"),
    "ToolProtectionConfig": ("myrm_agent_harness.agent.context_management.infra.schemas", "ToolProtectionConfig"),
    "ToolPruneMode": ("myrm_agent_harness.agent.context_management.infra.schemas", "ToolPruneMode"),
    "EvictionMark": ("myrm_agent_harness.agent.context_management.eviction_marks", "EvictionMark"),
    "acquire_context_lock": ("myrm_agent_harness.agent.context_management.infra.session_lock", "acquire_context_lock"),
    "build_default_processors": ("myrm_agent_harness.agent.context_management.pipeline", "build_default_processors"),
    "clear_all_locks": ("myrm_agent_harness.agent.context_management.infra.session_lock", "clear_all_locks"),
    "clear_artifact_tracker": ("myrm_agent_harness.agent.context_management.tracking.artifact_tracker", "clear_artifact_tracker"),
    "clear_task_metrics": ("myrm_agent_harness.agent.context_management.tracking.task_metrics", "clear_task_metrics"),
    "compress_messages_async": ("myrm_agent_harness.agent.context_management.strategies.compactor.compactor", "compress_messages_async"),
    "compress_tool_message_async": ("myrm_agent_harness.agent.context_management.strategies.compactor.compactor", "compress_tool_message_async"),
    "create_artifact_tracker": ("myrm_agent_harness.agent.context_management.tracking.artifact_tracker", "create_artifact_tracker"),
    "create_default_pipeline": ("myrm_agent_harness.agent.context_management.pipeline", "create_default_pipeline"),
    "create_filtered_result": ("myrm_agent_harness.agent.context_management.strategies.filter", "create_filtered_result"),
    "create_task_metrics": ("myrm_agent_harness.agent.context_management.tracking.task_metrics", "create_task_metrics"),
    "detect_content_type": ("myrm_agent_harness.agent.context_management.strategies.filters.base", "detect_content_type"),
    "format_filtered_message": ("myrm_agent_harness.agent.context_management.strategies.filter", "format_filtered_message"),
    "generate_structured_summary": ("myrm_agent_harness.agent.context_management.strategies.summary.summarizer", "generate_structured_summary"),
    "get_active_session_count": ("myrm_agent_harness.agent.context_management.infra.session_lock", "get_active_session_count"),
    "get_all_active_metrics": ("myrm_agent_harness.agent.context_management.tracking.task_metrics", "get_all_active_metrics"),
    "get_all_active_trackers": ("myrm_agent_harness.agent.context_management.tracking.artifact_tracker", "get_all_active_trackers"),
    "get_artifact_tracker": ("myrm_agent_harness.agent.context_management.tracking.artifact_tracker", "get_artifact_tracker"),
    "get_current_chat_id": ("myrm_agent_harness.agent.context_management.infra.session_lock", "get_current_chat_id"),
    "get_locked_session_count": ("myrm_agent_harness.agent.context_management.infra.session_lock", "get_locked_session_count"),
    "get_message_marks": ("myrm_agent_harness.agent.context_management.eviction_marks", "get_message_marks"),
    "get_or_create_artifact_tracker": ("myrm_agent_harness.agent.context_management.tracking.artifact_tracker", "get_or_create_artifact_tracker"),
    "get_or_create_task_metrics": ("myrm_agent_harness.agent.context_management.tracking.task_metrics", "get_or_create_task_metrics"),
    "get_session_lock": ("myrm_agent_harness.agent.context_management.infra.session_lock", "get_session_lock"),
    "get_task_metrics": ("myrm_agent_harness.agent.context_management.tracking.task_metrics", "get_task_metrics"),
    "has_message_marks": ("myrm_agent_harness.agent.context_management.eviction_marks", "has_message_marks"),
    "is_eviction_immune": ("myrm_agent_harness.agent.context_management.eviction_marks", "is_eviction_immune"),
    "record_archive_refetch_for_path": ("myrm_agent_harness.agent.context_management.tracking.task_metrics", "record_archive_refetch_for_path"),
    "reset_current_chat_id": ("myrm_agent_harness.agent.context_management.infra.session_lock", "reset_current_chat_id"),
    "resolve_cache_ttl_prune_policy": ("myrm_agent_harness.agent.context_management.infra.cache_policy", "resolve_cache_ttl_prune_policy"),
    "with_message_marks": ("myrm_agent_harness.agent.context_management.eviction_marks", "with_message_marks"),
    "set_current_chat_id": ("myrm_agent_harness.agent.context_management.infra.session_lock", "set_current_chat_id"),
    "should_filter": ("myrm_agent_harness.agent.context_management.strategies.filter", "should_filter"),
    "should_summarize": ("myrm_agent_harness.agent.context_management.strategies.summary.summarizer", "should_summarize"),
    "InvalidGeneratedTitleRecoverySuite": ("myrm_agent_harness.agent.context_management.title_recovery", "InvalidGeneratedTitleRecoverySuite"),
    "InvalidTitleReason": ("myrm_agent_harness.agent.context_management.title_recovery", "InvalidTitleReason"),
    "InvalidTitleTaxonomy": ("myrm_agent_harness.agent.context_management.title_recovery", "InvalidTitleTaxonomy"),
    "ProvisionalTitleRetryGate": ("myrm_agent_harness.agent.context_management.title_recovery", "ProvisionalTitleRetryGate"),
    "TitleRecoveryConfig": ("myrm_agent_harness.agent.context_management.title_recovery", "TitleRecoveryConfig"),
    "TitleRecoveryState": ("myrm_agent_harness.agent.context_management.title_recovery", "TitleRecoveryState"),
    "TitleRecoveryVerdict": ("myrm_agent_harness.agent.context_management.title_recovery", "TitleRecoveryVerdict"),
    "TitleValidationResult": ("myrm_agent_harness.agent.context_management.title_recovery", "TitleValidationResult"),
}

__all__ = [
    "COMPACT_RULES",
    "DEFAULT_BUSINESS_PROTECTED_TOOLS",
    "DEFAULT_CONTEXT_CONFIG",
    "DEFAULT_SOFT_ONLY_TOOLS",
    "FILTER_TOKEN_THRESHOLD",
    "STRUCTURAL_CONTENT_TYPES",
    "TOOL_PROTECTION_CONFIG",
    "AgentContext",
    "ArchiveRestoreBlockEvent",
    "ArtifactAction",
    "ArtifactRecord",
    "ArtifactTracker",
    "BaseFilter",
    "BaseProcessor",
    "CacheTtlPrunePolicy",
    "CacheUsageFeedback",
    "CompactToolCall",
    "CompressProcessor",
    "CompressionEvent",
    "CompressionIntent",
    "ContextArchiveReference",
    "ContextCompressOffloadCallback",
    "ContextConfig",
    "ContextOffloadResult",
    "ContextPipeline",
    "ContextSnapshotCallback",
    "ExplicitCacheProcessor",
    "FilterContext",
    "FilterProcessor",
    "FilterResult",
    "FilteredResult",
    "IMMUNE_MARKS",
    "ProcessorContext",
    "ReasoningAnchorProcessor",
    "RefetchEvent",
    "SessionNotesProcessor",
    "StructuralFilter",
    "StructuredSummary",
    "SummarizeProcessor",
    "TaskMetrics",
    "ThinkingBlockCleaner",
    "ToolProtectionConfig",
    "ToolPruneMode",
    "EvictionMark",
    "acquire_context_lock",
    "build_default_processors",
    "clear_all_locks",
    "clear_artifact_tracker",
    "clear_task_metrics",
    "compress_messages_async",
    "compress_tool_message_async",
    "create_artifact_tracker",
    "create_default_pipeline",
    "create_filtered_result",
    "create_task_metrics",
    "detect_content_type",
    "format_filtered_message",
    "generate_structured_summary",
    "get_active_session_count",
    "get_all_active_metrics",
    "get_all_active_trackers",
    "get_artifact_tracker",
    "get_current_chat_id",
    "get_locked_session_count",
    "get_message_marks",
    "get_or_create_artifact_tracker",
    "get_or_create_task_metrics",
    "get_session_lock",
    "get_task_metrics",
    "has_message_marks",
    "is_eviction_immune",
    "record_archive_refetch_for_path",
    "reset_current_chat_id",
    "resolve_cache_ttl_prune_policy",
    "with_message_marks",
    "set_current_chat_id",
    "should_filter",
    "should_summarize",
    "InvalidGeneratedTitleRecoverySuite",
    "InvalidTitleReason",
    "InvalidTitleTaxonomy",
    "ProvisionalTitleRetryGate",
    "TitleRecoveryConfig",
    "TitleRecoveryState",
    "TitleRecoveryVerdict",
    "TitleValidationResult",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
