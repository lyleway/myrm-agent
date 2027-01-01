"""Pluggable memory system for AI agents.

Protocol-first design: the framework defines only interfaces (Protocols)
and orchestration logic. Concrete storage backends are provided by the
application layer via dependency injection.

This facade re-exports only the names production code imports; every other
symbol is imported from the submodule that defines it.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.memory._internal.embedding_cache import EmbeddingCache
    from myrm_agent_harness.toolkits.memory._internal.memory_scanner import get_scan_metrics
    from myrm_agent_harness.toolkits.memory._internal.storage import (
        InvalidPendingEditError,
        MemoryError,
        MemoryNotFoundError,
        PendingTargetChangedError,
    )
    from myrm_agent_harness.toolkits.memory.config import MemoryConfig
    from myrm_agent_harness.toolkits.memory.domain_types import MemoryDomain, infer_domain_and_category
    from myrm_agent_harness.toolkits.memory.ephemeral_delta import (
        clear_ephemeral_deltas_for_session,
        get_shared_ephemeral_delta_store,
        record_ephemeral_memory_delta,
    )
    from myrm_agent_harness.toolkits.memory.manager import MemoryManager
    from myrm_agent_harness.toolkits.memory.metrics import get_search_metrics
    from myrm_agent_harness.toolkits.memory.observability import (
        MemoryInfluenceRef,
        MemoryOperationEvent,
        MemoryOperationKind,
        MemoryOperationStatus,
        MemoryRecallRoiGrade,
        MemorySpaceKind,
    )
    from myrm_agent_harness.toolkits.memory.onboarding import (
        FirstEncounterReport,
        MultiSourceOnboardingSampler,
        OnboardingInsightDistiller,
        OnboardingSampleOptions,
        OnboardingSourceRegistry,
    )
    from myrm_agent_harness.toolkits.memory.private_notebook import ModelPrivateNotebookManager
    from myrm_agent_harness.toolkits.memory.reliability import (
        MemoryArchiveManifest,
        MemoryArchivePayload,
        MemoryArchiveRestoreDryRunResult,
        MemoryArchiveRestoreItemStatus,
        MemoryArchiveRestoreMutationRef,
        MemoryArchiveRestorePlan,
        MemoryArchiveRestoreResult,
        MemoryArchiveRestoreRollbackPreview,
        MemoryArchiveRestoreRollbackResult,
        MemoryArchiveRestoreSectionPlan,
        MemoryArchiveRestoreSecurityFinding,
        MemoryArchiveRestoreSecurityVerdict,
        MemoryArchiveRestoreStatus,
        MemoryArchiveSection,
        MemoryArchiveSectionName,
        MemoryImportDryRunResult,
        MemoryImportDryRunSummary,
        MemoryImportMappingItem,
        MemoryImportPlan,
        MemoryImportPlanItem,
        MemoryImportSource,
        MemoryRecallBenchmarkCase,
        MemoryRecallBenchmarkResult,
        MemoryReliabilityStatus,
        MemoryRepairExecutionResult,
        summarize_recall_benchmark,
    )
    from myrm_agent_harness.toolkits.memory.setup import create_local_memory_manager, open_local_graph_store
    from myrm_agent_harness.toolkits.memory.strategies import (
        DynamicPreferenceFitter,
        DynamicPreferenceVector,
        PreferenceDimension,
    )
    from myrm_agent_harness.toolkits.memory.tool_guidance import ToolGuidanceItem, synthesize_tool_guidance
    from myrm_agent_harness.toolkits.memory.two_layer_dialectic import (
        BaseContextPayload,
        DialecticConflictCandidate,
        DialecticReconciliationConfig,
        DialecticReconciliationResult,
        MultiPassDialecticReconciler,
        TwoLayerContextInjectionResult,
        TwoLayerContextInjector,
    )
    from myrm_agent_harness.toolkits.memory.types import (
        EpisodicMemory,
        MemoryStatus,
        MemoryType,
        ProceduralMemory,
        ProfileAttributeSnapshot,
        SemanticMemory,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "ModelPrivateNotebookManager": ("myrm_agent_harness.toolkits.memory.private_notebook", "ModelPrivateNotebookManager"),
    "DynamicPreferenceFitter": ("myrm_agent_harness.toolkits.memory.strategies", "DynamicPreferenceFitter"),
    "DynamicPreferenceVector": ("myrm_agent_harness.toolkits.memory.strategies", "DynamicPreferenceVector"),
    "EmbeddingCache": ("myrm_agent_harness.toolkits.memory._internal.embedding_cache", "EmbeddingCache"),
    "EpisodicMemory": ("myrm_agent_harness.toolkits.memory.types", "EpisodicMemory"),
    "infer_domain_and_category": ("myrm_agent_harness.toolkits.memory.domain_types", "infer_domain_and_category"),
    "MemoryDomain": ("myrm_agent_harness.toolkits.memory.domain_types", "MemoryDomain"),
    "MemoryArchiveManifest": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryArchiveManifest"),
    "MemoryArchivePayload": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryArchivePayload"),
    "MemoryArchiveRestoreDryRunResult": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryArchiveRestoreDryRunResult"),
    "MemoryArchiveRestoreItemStatus": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryArchiveRestoreItemStatus"),
    "MemoryArchiveRestoreMutationRef": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryArchiveRestoreMutationRef"),
    "MemoryArchiveRestorePlan": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryArchiveRestorePlan"),
    "MemoryArchiveRestoreResult": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryArchiveRestoreResult"),
    "MemoryArchiveRestoreRollbackPreview": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryArchiveRestoreRollbackPreview"),
    "MemoryArchiveRestoreRollbackResult": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryArchiveRestoreRollbackResult"),
    "MemoryArchiveRestoreSectionPlan": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryArchiveRestoreSectionPlan"),
    "MemoryArchiveRestoreSecurityFinding": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryArchiveRestoreSecurityFinding"),
    "MemoryArchiveRestoreSecurityVerdict": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryArchiveRestoreSecurityVerdict"),
    "MemoryArchiveRestoreStatus": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryArchiveRestoreStatus"),
    "MemoryArchiveSection": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryArchiveSection"),
    "MemoryArchiveSectionName": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryArchiveSectionName"),
    "MemoryConfig": ("myrm_agent_harness.toolkits.memory.config", "MemoryConfig"),
    "InvalidPendingEditError": ("myrm_agent_harness.toolkits.memory._internal.storage", "InvalidPendingEditError"),
    "PendingTargetChangedError": ("myrm_agent_harness.toolkits.memory._internal.storage", "PendingTargetChangedError"),
    "MemoryError": ("myrm_agent_harness.toolkits.memory._internal.storage", "MemoryError"),
    "MemoryImportDryRunResult": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryImportDryRunResult"),
    "MemoryImportDryRunSummary": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryImportDryRunSummary"),
    "MemoryImportMappingItem": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryImportMappingItem"),
    "MemoryImportPlan": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryImportPlan"),
    "MemoryImportPlanItem": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryImportPlanItem"),
    "MemoryImportSource": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryImportSource"),
    "MemoryInfluenceRef": ("myrm_agent_harness.toolkits.memory.observability", "MemoryInfluenceRef"),
    "MemoryManager": ("myrm_agent_harness.toolkits.memory.manager", "MemoryManager"),
    "MemoryNotFoundError": ("myrm_agent_harness.toolkits.memory._internal.storage", "MemoryNotFoundError"),
    "MemoryOperationEvent": ("myrm_agent_harness.toolkits.memory.observability", "MemoryOperationEvent"),
    "MemoryOperationKind": ("myrm_agent_harness.toolkits.memory.observability", "MemoryOperationKind"),
    "MemoryOperationStatus": ("myrm_agent_harness.toolkits.memory.observability", "MemoryOperationStatus"),
    "MemoryRecallBenchmarkCase": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryRecallBenchmarkCase"),
    "MemoryRecallBenchmarkResult": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryRecallBenchmarkResult"),
    "MemoryRecallRoiGrade": ("myrm_agent_harness.toolkits.memory.observability", "MemoryRecallRoiGrade"),
    "MemoryReliabilityStatus": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryReliabilityStatus"),
    "MemoryRepairExecutionResult": ("myrm_agent_harness.toolkits.memory.reliability", "MemoryRepairExecutionResult"),
    "MemorySpaceKind": ("myrm_agent_harness.toolkits.memory.observability", "MemorySpaceKind"),
    "MemoryStatus": ("myrm_agent_harness.toolkits.memory.types", "MemoryStatus"),
    "MemoryType": ("myrm_agent_harness.toolkits.memory.types", "MemoryType"),
    "ProceduralMemory": ("myrm_agent_harness.toolkits.memory.types", "ProceduralMemory"),
    "PreferenceDimension": ("myrm_agent_harness.toolkits.memory.strategies", "PreferenceDimension"),
    "ProfileAttributeSnapshot": ("myrm_agent_harness.toolkits.memory.types", "ProfileAttributeSnapshot"),
    "SemanticMemory": ("myrm_agent_harness.toolkits.memory.types", "SemanticMemory"),
    "ToolGuidanceItem": ("myrm_agent_harness.toolkits.memory.tool_guidance", "ToolGuidanceItem"),
    "synthesize_tool_guidance": ("myrm_agent_harness.toolkits.memory.tool_guidance", "synthesize_tool_guidance"),
    "create_local_memory_manager": ("myrm_agent_harness.toolkits.memory.setup", "create_local_memory_manager"),
    "open_local_graph_store": ("myrm_agent_harness.toolkits.memory.setup", "open_local_graph_store"),
    "clear_ephemeral_deltas_for_session": ("myrm_agent_harness.toolkits.memory.ephemeral_delta", "clear_ephemeral_deltas_for_session"),
    "get_shared_ephemeral_delta_store": ("myrm_agent_harness.toolkits.memory.ephemeral_delta", "get_shared_ephemeral_delta_store"),
    "record_ephemeral_memory_delta": ("myrm_agent_harness.toolkits.memory.ephemeral_delta", "record_ephemeral_memory_delta"),
    "get_scan_metrics": ("myrm_agent_harness.toolkits.memory._internal.memory_scanner", "get_scan_metrics"),
    "get_search_metrics": ("myrm_agent_harness.toolkits.memory.metrics", "get_search_metrics"),
    "summarize_recall_benchmark": ("myrm_agent_harness.toolkits.memory.reliability", "summarize_recall_benchmark"),
    "FirstEncounterReport": ("myrm_agent_harness.toolkits.memory.onboarding", "FirstEncounterReport"),
    "MultiSourceOnboardingSampler": ("myrm_agent_harness.toolkits.memory.onboarding", "MultiSourceOnboardingSampler"),
    "OnboardingInsightDistiller": ("myrm_agent_harness.toolkits.memory.onboarding", "OnboardingInsightDistiller"),
    "OnboardingSampleOptions": ("myrm_agent_harness.toolkits.memory.onboarding", "OnboardingSampleOptions"),
    "OnboardingSourceRegistry": ("myrm_agent_harness.toolkits.memory.onboarding", "OnboardingSourceRegistry"),
    "BaseContextPayload": ("myrm_agent_harness.toolkits.memory.two_layer_dialectic", "BaseContextPayload"),
    "DialecticConflictCandidate": ("myrm_agent_harness.toolkits.memory.two_layer_dialectic", "DialecticConflictCandidate"),
    "DialecticReconciliationConfig": ("myrm_agent_harness.toolkits.memory.two_layer_dialectic", "DialecticReconciliationConfig"),
    "DialecticReconciliationResult": ("myrm_agent_harness.toolkits.memory.two_layer_dialectic", "DialecticReconciliationResult"),
    "MultiPassDialecticReconciler": ("myrm_agent_harness.toolkits.memory.two_layer_dialectic", "MultiPassDialecticReconciler"),
    "TwoLayerContextInjectionResult": ("myrm_agent_harness.toolkits.memory.two_layer_dialectic", "TwoLayerContextInjectionResult"),
    "TwoLayerContextInjector": ("myrm_agent_harness.toolkits.memory.two_layer_dialectic", "TwoLayerContextInjector"),
}

__all__ = [
    "ModelPrivateNotebookManager",
    "DynamicPreferenceFitter",
    "DynamicPreferenceVector",
    "EmbeddingCache",
    "EpisodicMemory",
    "infer_domain_and_category",
    "MemoryDomain",
    "MemoryArchiveManifest",
    "MemoryArchivePayload",
    "MemoryArchiveRestoreDryRunResult",
    "MemoryArchiveRestoreItemStatus",
    "MemoryArchiveRestoreMutationRef",
    "MemoryArchiveRestorePlan",
    "MemoryArchiveRestoreResult",
    "MemoryArchiveRestoreRollbackPreview",
    "MemoryArchiveRestoreRollbackResult",
    "MemoryArchiveRestoreSectionPlan",
    "MemoryArchiveRestoreSecurityFinding",
    "MemoryArchiveRestoreSecurityVerdict",
    "MemoryArchiveRestoreStatus",
    "MemoryArchiveSection",
    "MemoryArchiveSectionName",
    "MemoryConfig",
    "InvalidPendingEditError",
    "PendingTargetChangedError",
    "MemoryError",
    "MemoryImportDryRunResult",
    "MemoryImportDryRunSummary",
    "MemoryImportMappingItem",
    "MemoryImportPlan",
    "MemoryImportPlanItem",
    "MemoryImportSource",
    "MemoryInfluenceRef",
    "MemoryManager",
    "MemoryNotFoundError",
    "MemoryOperationEvent",
    "MemoryOperationKind",
    "MemoryOperationStatus",
    "MemoryRecallBenchmarkCase",
    "MemoryRecallBenchmarkResult",
    "MemoryRecallRoiGrade",
    "MemoryReliabilityStatus",
    "MemoryRepairExecutionResult",
    "MemorySpaceKind",
    "MemoryStatus",
    "MemoryType",
    "ProceduralMemory",
    "PreferenceDimension",
    "ProfileAttributeSnapshot",
    "SemanticMemory",
    "ToolGuidanceItem",
    "synthesize_tool_guidance",
    "create_local_memory_manager",
    "open_local_graph_store",
    "clear_ephemeral_deltas_for_session",
    "get_shared_ephemeral_delta_store",
    "record_ephemeral_memory_delta",
    "get_scan_metrics",
    "get_search_metrics",
    "summarize_recall_benchmark",
    "FirstEncounterReport",
    "MultiSourceOnboardingSampler",
    "OnboardingInsightDistiller",
    "OnboardingSampleOptions",
    "OnboardingSourceRegistry",
    "BaseContextPayload",
    "DialecticConflictCandidate",
    "DialecticReconciliationConfig",
    "DialecticReconciliationResult",
    "MultiPassDialecticReconciler",
    "TwoLayerContextInjectionResult",
    "TwoLayerContextInjector",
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
