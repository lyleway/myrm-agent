"""Context lifecycle management — cleanup, config, metrics, tracking, reading, offload."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.runtime.context.cleanup import cleanup_context_files_async, cleanup_context_files_local
    from myrm_agent_harness.runtime.context.cleanup_task import ContextCleanupScheduler
    from myrm_agent_harness.runtime.context.file_access_tracker import FileAccessTracker, get_file_access_tracker
    from myrm_agent_harness.runtime.context.instance_metrics import (
        ContextMetrics,
        get_context_metrics,
        set_context_metrics,
    )
    from myrm_agent_harness.runtime.context.offload import (
        cleanup_orphan_context_files,
        cleanup_orphan_context_files_async,
        create_compress_offload_callback,
    )
    from myrm_agent_harness.runtime.context.token_estimator import (
        CompactionBudgetSettings,
        ProviderUsageAnchor,
        estimate_context_tokens_anchored,
        extract_provider_usage_anchor,
        is_compaction_triggered,
    )
    from myrm_agent_harness.runtime.context.transcripts import (
        CanonicalToolCall,
        CanonicalTranscriptTurn,
        CanonicalTurnRole,
        ClaudeTranscriptParser,
        SandboxPathRemapper,
        ToolOutputCompactor,
        TranscriptParseResult,
    )
    from myrm_agent_harness.runtime.context.transparent_reader import (
        TransparentFileReader,
        read_context_file_async,
        read_context_file_sync,
    )
    from myrm_agent_harness.runtime.context.tree_state import PLAN_SLOT_KEY, fold_branch_todo_state

_EXPORTS: dict[str, tuple[str, str]] = {
    "ContextCleanupScheduler": ("myrm_agent_harness.runtime.context.cleanup_task", "ContextCleanupScheduler"),
    "ContextMetrics": ("myrm_agent_harness.runtime.context.instance_metrics", "ContextMetrics"),
    "FileAccessTracker": ("myrm_agent_harness.runtime.context.file_access_tracker", "FileAccessTracker"),
    "TransparentFileReader": ("myrm_agent_harness.runtime.context.transparent_reader", "TransparentFileReader"),
    "cleanup_context_files_async": ("myrm_agent_harness.runtime.context.cleanup", "cleanup_context_files_async"),
    "cleanup_context_files_local": ("myrm_agent_harness.runtime.context.cleanup", "cleanup_context_files_local"),
    "cleanup_orphan_context_files": ("myrm_agent_harness.runtime.context.offload", "cleanup_orphan_context_files"),
    "cleanup_orphan_context_files_async": ("myrm_agent_harness.runtime.context.offload", "cleanup_orphan_context_files_async"),
    "create_compress_offload_callback": ("myrm_agent_harness.runtime.context.offload", "create_compress_offload_callback"),
    "get_context_metrics": ("myrm_agent_harness.runtime.context.instance_metrics", "get_context_metrics"),
    "get_file_access_tracker": ("myrm_agent_harness.runtime.context.file_access_tracker", "get_file_access_tracker"),
    "read_context_file_async": ("myrm_agent_harness.runtime.context.transparent_reader", "read_context_file_async"),
    "read_context_file_sync": ("myrm_agent_harness.runtime.context.transparent_reader", "read_context_file_sync"),
    "set_context_metrics": ("myrm_agent_harness.runtime.context.instance_metrics", "set_context_metrics"),
    "CanonicalTurnRole": ("myrm_agent_harness.runtime.context.transcripts", "CanonicalTurnRole"),
    "CanonicalToolCall": ("myrm_agent_harness.runtime.context.transcripts", "CanonicalToolCall"),
    "CanonicalTranscriptTurn": ("myrm_agent_harness.runtime.context.transcripts", "CanonicalTranscriptTurn"),
    "TranscriptParseResult": ("myrm_agent_harness.runtime.context.transcripts", "TranscriptParseResult"),
    "SandboxPathRemapper": ("myrm_agent_harness.runtime.context.transcripts", "SandboxPathRemapper"),
    "ToolOutputCompactor": ("myrm_agent_harness.runtime.context.transcripts", "ToolOutputCompactor"),
    "ClaudeTranscriptParser": ("myrm_agent_harness.runtime.context.transcripts", "ClaudeTranscriptParser"),
    "PLAN_SLOT_KEY": ("myrm_agent_harness.runtime.context.tree_state", "PLAN_SLOT_KEY"),
    "fold_branch_todo_state": ("myrm_agent_harness.runtime.context.tree_state", "fold_branch_todo_state"),
    "CompactionBudgetSettings": ("myrm_agent_harness.runtime.context.token_estimator", "CompactionBudgetSettings"),
    "ProviderUsageAnchor": ("myrm_agent_harness.runtime.context.token_estimator", "ProviderUsageAnchor"),
    "estimate_context_tokens_anchored": ("myrm_agent_harness.runtime.context.token_estimator", "estimate_context_tokens_anchored"),
    "extract_provider_usage_anchor": ("myrm_agent_harness.runtime.context.token_estimator", "extract_provider_usage_anchor"),
    "is_compaction_triggered": ("myrm_agent_harness.runtime.context.token_estimator", "is_compaction_triggered"),
}

__all__ = [
    "ContextCleanupScheduler",
    "ContextMetrics",
    "FileAccessTracker",
    "TransparentFileReader",
    "cleanup_context_files_async",
    "cleanup_context_files_local",
    "cleanup_orphan_context_files",
    "cleanup_orphan_context_files_async",
    "create_compress_offload_callback",
    "get_context_metrics",
    "get_file_access_tracker",
    "read_context_file_async",
    "read_context_file_sync",
    "set_context_metrics",
    "CanonicalTurnRole",
    "CanonicalToolCall",
    "CanonicalTranscriptTurn",
    "TranscriptParseResult",
    "SandboxPathRemapper",
    "ToolOutputCompactor",
    "ClaudeTranscriptParser",
    "PLAN_SLOT_KEY",
    "fold_branch_todo_state",
    "CompactionBudgetSettings",
    "ProviderUsageAnchor",
    "estimate_context_tokens_anchored",
    "extract_provider_usage_anchor",
    "is_compaction_triggered",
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
