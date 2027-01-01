"""[INPUT]
- .cache (POS: 缓存配置)
- .callbacks (POS: 回调协议)
- .config (POS: 上下文配置)
- .offload (POS: offload 类型)
- ..schemas_pre_compact (POS: 预压缩三态决策契约)
- .summary (POS: 摘要模型)
- .tool_protection (POS: 工具保护)

[OUTPUT]
- 上下文管理的全部配置、模型与回调协议

[POS]
`myrm_agent_harness.agent.context_management.infra.schemas` 的唯一门面；实现按配置/保护/缓存/offload/摘要/回调分层。
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.context_management.infra.schemas.cache import (
        DEFAULT_CACHE_TTL_PRUNE_CONFIG,
        CacheTtlPruneConfig,
        CacheUsageFeedback,
    )
    from myrm_agent_harness.agent.context_management.infra.schemas.callbacks import (
        ContextCompressEvictionCallback,
        ContextCompressOffloadCallback,
        ContextSnapshotCallback,
        SummaryPersistCallback,
    )
    from myrm_agent_harness.agent.context_management.infra.schemas.config import (
        COMPRESS_MIN_SAVE_DEFAULT,
        DEFAULT_CONTEXT_CONFIG,
        MAIN_LLM_MAX_CONTEXT_TOKENS_METADATA_KEY,
        SUMMARIZER_MAX_CONTEXT_TOKENS_METADATA_KEY,
        ContextConfig,
        get_compress_min_save_for_model,
    )
    from myrm_agent_harness.agent.context_management.infra.schemas.offload import (
        ContextOffloadFailureKind,
        ContextOffloadResult,
        EvictedToolCall,
        normalize_context_offload_result,
    )
    from myrm_agent_harness.agent.context_management.infra.schemas.summary import (
        CompactToolCall,
        CompressionIntent,
        StructuredSummary,
    )
    from myrm_agent_harness.agent.context_management.infra.schemas.tool_protection import (
        BUILTIN_ACTIVE_PRUNE_NEVER_TOOLS,
        BUILTIN_FILTER_PROTECTED_TOOLS,
        BUILTIN_TTL_PROTECTED_TOOLS,
        DEFAULT_BUSINESS_PROTECTED_TOOLS,
        DEFAULT_SOFT_ONLY_TOOLS,
        TOOL_PROTECTION_CONFIG,
        ToolProtectionConfig,
        ToolPruneMode,
    )
    from myrm_agent_harness.agent.context_management.infra.schemas_pre_compact import (
        CANCEL_COMPACTION_METADATA_KEY,
        PRE_COMPACT_DECISION_METADATA_KEY,
        PRE_COMPACT_INJECTION_METADATA_KEY,
        PRE_COMPACT_MESSAGE_METADATA_KEY,
        PRE_COMPACT_REPLACEMENT_SUMMARY_METADATA_KEY,
        ContextPreCompactCallback,
        PreCompactAction,
        PreCompactDecision,
        PreCompactInjection,
        normalize_pre_compact_decision,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "BUILTIN_ACTIVE_PRUNE_NEVER_TOOLS": ("myrm_agent_harness.agent.context_management.infra.schemas.tool_protection", "BUILTIN_ACTIVE_PRUNE_NEVER_TOOLS"),
    "BUILTIN_FILTER_PROTECTED_TOOLS": ("myrm_agent_harness.agent.context_management.infra.schemas.tool_protection", "BUILTIN_FILTER_PROTECTED_TOOLS"),
    "BUILTIN_TTL_PROTECTED_TOOLS": ("myrm_agent_harness.agent.context_management.infra.schemas.tool_protection", "BUILTIN_TTL_PROTECTED_TOOLS"),
    "CANCEL_COMPACTION_METADATA_KEY": ("myrm_agent_harness.agent.context_management.infra.schemas_pre_compact", "CANCEL_COMPACTION_METADATA_KEY"),
    "COMPRESS_MIN_SAVE_DEFAULT": ("myrm_agent_harness.agent.context_management.infra.schemas.config", "COMPRESS_MIN_SAVE_DEFAULT"),
    "DEFAULT_BUSINESS_PROTECTED_TOOLS": ("myrm_agent_harness.agent.context_management.infra.schemas.tool_protection", "DEFAULT_BUSINESS_PROTECTED_TOOLS"),
    "DEFAULT_CACHE_TTL_PRUNE_CONFIG": ("myrm_agent_harness.agent.context_management.infra.schemas.cache", "DEFAULT_CACHE_TTL_PRUNE_CONFIG"),
    "DEFAULT_CONTEXT_CONFIG": ("myrm_agent_harness.agent.context_management.infra.schemas.config", "DEFAULT_CONTEXT_CONFIG"),
    "DEFAULT_SOFT_ONLY_TOOLS": ("myrm_agent_harness.agent.context_management.infra.schemas.tool_protection", "DEFAULT_SOFT_ONLY_TOOLS"),
    "MAIN_LLM_MAX_CONTEXT_TOKENS_METADATA_KEY": ("myrm_agent_harness.agent.context_management.infra.schemas.config", "MAIN_LLM_MAX_CONTEXT_TOKENS_METADATA_KEY"),
    "PRE_COMPACT_DECISION_METADATA_KEY": ("myrm_agent_harness.agent.context_management.infra.schemas_pre_compact", "PRE_COMPACT_DECISION_METADATA_KEY"),
    "PRE_COMPACT_INJECTION_METADATA_KEY": ("myrm_agent_harness.agent.context_management.infra.schemas_pre_compact", "PRE_COMPACT_INJECTION_METADATA_KEY"),
    "PRE_COMPACT_MESSAGE_METADATA_KEY": ("myrm_agent_harness.agent.context_management.infra.schemas_pre_compact", "PRE_COMPACT_MESSAGE_METADATA_KEY"),
    "PRE_COMPACT_REPLACEMENT_SUMMARY_METADATA_KEY": ("myrm_agent_harness.agent.context_management.infra.schemas_pre_compact", "PRE_COMPACT_REPLACEMENT_SUMMARY_METADATA_KEY"),
    "SUMMARIZER_MAX_CONTEXT_TOKENS_METADATA_KEY": ("myrm_agent_harness.agent.context_management.infra.schemas.config", "SUMMARIZER_MAX_CONTEXT_TOKENS_METADATA_KEY"),
    "TOOL_PROTECTION_CONFIG": ("myrm_agent_harness.agent.context_management.infra.schemas.tool_protection", "TOOL_PROTECTION_CONFIG"),
    "CacheTtlPruneConfig": ("myrm_agent_harness.agent.context_management.infra.schemas.cache", "CacheTtlPruneConfig"),
    "CacheUsageFeedback": ("myrm_agent_harness.agent.context_management.infra.schemas.cache", "CacheUsageFeedback"),
    "CompactToolCall": ("myrm_agent_harness.agent.context_management.infra.schemas.summary", "CompactToolCall"),
    "CompressionIntent": ("myrm_agent_harness.agent.context_management.infra.schemas.summary", "CompressionIntent"),
    "ContextCompressEvictionCallback": ("myrm_agent_harness.agent.context_management.infra.schemas.callbacks", "ContextCompressEvictionCallback"),
    "ContextCompressOffloadCallback": ("myrm_agent_harness.agent.context_management.infra.schemas.callbacks", "ContextCompressOffloadCallback"),
    "ContextConfig": ("myrm_agent_harness.agent.context_management.infra.schemas.config", "ContextConfig"),
    "ContextOffloadFailureKind": ("myrm_agent_harness.agent.context_management.infra.schemas.offload", "ContextOffloadFailureKind"),
    "ContextOffloadResult": ("myrm_agent_harness.agent.context_management.infra.schemas.offload", "ContextOffloadResult"),
    "ContextPreCompactCallback": ("myrm_agent_harness.agent.context_management.infra.schemas_pre_compact", "ContextPreCompactCallback"),
    "ContextSnapshotCallback": ("myrm_agent_harness.agent.context_management.infra.schemas.callbacks", "ContextSnapshotCallback"),
    "EvictedToolCall": ("myrm_agent_harness.agent.context_management.infra.schemas.offload", "EvictedToolCall"),
    "PreCompactAction": ("myrm_agent_harness.agent.context_management.infra.schemas_pre_compact", "PreCompactAction"),
    "PreCompactDecision": ("myrm_agent_harness.agent.context_management.infra.schemas_pre_compact", "PreCompactDecision"),
    "PreCompactInjection": ("myrm_agent_harness.agent.context_management.infra.schemas_pre_compact", "PreCompactInjection"),
    "StructuredSummary": ("myrm_agent_harness.agent.context_management.infra.schemas.summary", "StructuredSummary"),
    "SummaryPersistCallback": ("myrm_agent_harness.agent.context_management.infra.schemas.callbacks", "SummaryPersistCallback"),
    "ToolProtectionConfig": ("myrm_agent_harness.agent.context_management.infra.schemas.tool_protection", "ToolProtectionConfig"),
    "ToolPruneMode": ("myrm_agent_harness.agent.context_management.infra.schemas.tool_protection", "ToolPruneMode"),
    "get_compress_min_save_for_model": ("myrm_agent_harness.agent.context_management.infra.schemas.config", "get_compress_min_save_for_model"),
    "normalize_context_offload_result": ("myrm_agent_harness.agent.context_management.infra.schemas.offload", "normalize_context_offload_result"),
    "normalize_pre_compact_decision": ("myrm_agent_harness.agent.context_management.infra.schemas_pre_compact", "normalize_pre_compact_decision"),
}

__all__ = [
    "BUILTIN_ACTIVE_PRUNE_NEVER_TOOLS",
    "BUILTIN_FILTER_PROTECTED_TOOLS",
    "BUILTIN_TTL_PROTECTED_TOOLS",
    "CANCEL_COMPACTION_METADATA_KEY",
    "COMPRESS_MIN_SAVE_DEFAULT",
    "DEFAULT_BUSINESS_PROTECTED_TOOLS",
    "DEFAULT_CACHE_TTL_PRUNE_CONFIG",
    "DEFAULT_CONTEXT_CONFIG",
    "DEFAULT_SOFT_ONLY_TOOLS",
    "MAIN_LLM_MAX_CONTEXT_TOKENS_METADATA_KEY",
    "PRE_COMPACT_DECISION_METADATA_KEY",
    "PRE_COMPACT_INJECTION_METADATA_KEY",
    "PRE_COMPACT_MESSAGE_METADATA_KEY",
    "PRE_COMPACT_REPLACEMENT_SUMMARY_METADATA_KEY",
    "SUMMARIZER_MAX_CONTEXT_TOKENS_METADATA_KEY",
    "TOOL_PROTECTION_CONFIG",
    "CacheTtlPruneConfig",
    "CacheUsageFeedback",
    "CompactToolCall",
    "CompressionIntent",
    "ContextCompressEvictionCallback",
    "ContextCompressOffloadCallback",
    "ContextConfig",
    "ContextOffloadFailureKind",
    "ContextOffloadResult",
    "ContextPreCompactCallback",
    "ContextSnapshotCallback",
    "EvictedToolCall",
    "PreCompactAction",
    "PreCompactDecision",
    "PreCompactInjection",
    "StructuredSummary",
    "SummaryPersistCallback",
    "ToolProtectionConfig",
    "ToolPruneMode",
    "get_compress_min_save_for_model",
    "normalize_context_offload_result",
    "normalize_pre_compact_decision",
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
