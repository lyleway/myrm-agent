"""Optional memory strategies: forgetting, extraction, deduplication, consolidation."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.memory.strategies.behavioral_measurement import (
        BehavioralMessage,
        BehavioralStatsOptions,
        RoutineMeasurement,
        compute_routine_measurement,
        generate_behavioral_profile_candidates,
        percentile,
    )
    from myrm_agent_harness.toolkits.memory.strategies.blind_spot import (
        BlindSpotCandidate,
        BlindSpotKnowledgePatch,
        BlindSpotReport,
        PatchTargetType,
        extract_blind_spot_patches,
    )
    from myrm_agent_harness.toolkits.memory.strategies.clean_reducer import (
        CleanReductionResult,
        CleanTranscriptReducer,
        CleanTurn,
        clean_reduce_transcript,
    )
    from myrm_agent_harness.toolkits.memory.strategies.conflict_merger import (
        ConflictDetail,
        MergeAction,
        MergeRelation,
        MergeResult,
        classify_relation,
        merge_evidence_references,
        merge_memory_candidate,
    )
    from myrm_agent_harness.toolkits.memory.strategies.consolidation import (
        ConsolidationStats,
        run_consolidation,
        should_consolidate,
    )
    from myrm_agent_harness.toolkits.memory.strategies.dedup_hash_cache import HashCacheMetrics
    from myrm_agent_harness.toolkits.memory.strategies.dedup_types import DeduplicationDecision
    from myrm_agent_harness.toolkits.memory.strategies.deduplicator import SmartDeduplicator
    from myrm_agent_harness.toolkits.memory.strategies.distillation_guards import (
        DistillationCandidate,
        DistillationGuardRejectionError,
        DistillationGuardResult,
        DistillationOrigin,
        DistillationRejectionCode,
        EvidenceReference,
        SelfIdentityState,
        assert_distillable,
        assert_has_evidence,
        check_distillable,
        filter_distillable_messages,
        filter_memories_with_evidence,
        is_valid_evidence_reference,
    )
    from myrm_agent_harness.toolkits.memory.strategies.dynamic_preference import (
        DynamicPreferenceFitter,
        DynamicPreferenceVector,
        FeedbackAction,
        PreferenceDimension,
    )
    from myrm_agent_harness.toolkits.memory.strategies.exact_fact import ExactFactClassifier
    from myrm_agent_harness.toolkits.memory.strategies.extractor import (
        ExtractedMemory,
        ExtractionConfig,
        ExtractionResult,
        MemoryExtractor,
        extract_memories_from_conversation,
    )
    from myrm_agent_harness.toolkits.memory.strategies.forgetting import (
        ForgettingConfig,
        ForgettingResult,
        ForgettingStrategy,
        RetentionScore,
    )
    from myrm_agent_harness.toolkits.memory.strategies.gravity_decay import (
        GravityDecayConfig,
        GravityDecayScorer,
        compute_gravity_decay,
    )
    from myrm_agent_harness.toolkits.memory.strategies.implicit_feedback import (
        CorrectionAction,
        CorrectionProposal,
        ImplicitFeedbackResult,
        detect_implicit_feedback,
        plan_memory_corrections,
    )
    from myrm_agent_harness.toolkits.memory.strategies.incremental_transcript import (
        IncrementalTranscriptParser,
        TranscriptIncrementalChunk,
        TranscriptTurn,
    )
    from myrm_agent_harness.toolkits.memory.strategies.merger import (
        ConfidenceEvolutionEngine,
        ConflictItem,
        DeterministicThreeStateMerger,
        MergeDecision,
        MergeState,
    )
    from myrm_agent_harness.toolkits.memory.strategies.named_entity_guard import (
        CriticalEntity,
        CriticalEntityType,
        NamedEntityGuard,
        NamedEntityGuardVerdict,
    )
    from myrm_agent_harness.toolkits.memory.strategies.sparse_mutation import (
        MinimalOverwritePipeline,
        SparseSemanticMaskGenerator,
        apply_sparse_mutation,
    )
    from myrm_agent_harness.toolkits.memory.strategies.sparse_parser import SemanticSlotParser
    from myrm_agent_harness.toolkits.memory.strategies.sparse_types import (
        SemanticSlot,
        SlotAction,
        SlotKind,
        SparseMaskItem,
        SparseMutationResult,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "BehavioralMessage": ("myrm_agent_harness.toolkits.memory.strategies.behavioral_measurement", "BehavioralMessage"),
    "BehavioralStatsOptions": ("myrm_agent_harness.toolkits.memory.strategies.behavioral_measurement", "BehavioralStatsOptions"),
    "BlindSpotCandidate": ("myrm_agent_harness.toolkits.memory.strategies.blind_spot", "BlindSpotCandidate"),
    "BlindSpotKnowledgePatch": ("myrm_agent_harness.toolkits.memory.strategies.blind_spot", "BlindSpotKnowledgePatch"),
    "BlindSpotReport": ("myrm_agent_harness.toolkits.memory.strategies.blind_spot", "BlindSpotReport"),
    "ConflictDetail": ("myrm_agent_harness.toolkits.memory.strategies.conflict_merger", "ConflictDetail"),
    "ConsolidationStats": ("myrm_agent_harness.toolkits.memory.strategies.consolidation", "ConsolidationStats"),
    "CorrectionAction": ("myrm_agent_harness.toolkits.memory.strategies.implicit_feedback", "CorrectionAction"),
    "CorrectionProposal": ("myrm_agent_harness.toolkits.memory.strategies.implicit_feedback", "CorrectionProposal"),
    "DeduplicationDecision": ("myrm_agent_harness.toolkits.memory.strategies.dedup_types", "DeduplicationDecision"),
    "DistillationCandidate": ("myrm_agent_harness.toolkits.memory.strategies.distillation_guards", "DistillationCandidate"),
    "DistillationGuardRejectionError": ("myrm_agent_harness.toolkits.memory.strategies.distillation_guards", "DistillationGuardRejectionError"),
    "DistillationGuardResult": ("myrm_agent_harness.toolkits.memory.strategies.distillation_guards", "DistillationGuardResult"),
    "DistillationOrigin": ("myrm_agent_harness.toolkits.memory.strategies.distillation_guards", "DistillationOrigin"),
    "DistillationRejectionCode": ("myrm_agent_harness.toolkits.memory.strategies.distillation_guards", "DistillationRejectionCode"),
    "EvidenceReference": ("myrm_agent_harness.toolkits.memory.strategies.distillation_guards", "EvidenceReference"),
    "ExactFactClassifier": ("myrm_agent_harness.toolkits.memory.strategies.exact_fact", "ExactFactClassifier"),
    "ExtractedMemory": ("myrm_agent_harness.toolkits.memory.strategies.extractor", "ExtractedMemory"),
    "CleanReductionResult": ("myrm_agent_harness.toolkits.memory.strategies.clean_reducer", "CleanReductionResult"),
    "CleanTranscriptReducer": ("myrm_agent_harness.toolkits.memory.strategies.clean_reducer", "CleanTranscriptReducer"),
    "CleanTurn": ("myrm_agent_harness.toolkits.memory.strategies.clean_reducer", "CleanTurn"),
    "clean_reduce_transcript": ("myrm_agent_harness.toolkits.memory.strategies.clean_reducer", "clean_reduce_transcript"),
    "ExtractionConfig": ("myrm_agent_harness.toolkits.memory.strategies.extractor", "ExtractionConfig"),
    "ExtractionResult": ("myrm_agent_harness.toolkits.memory.strategies.extractor", "ExtractionResult"),
    "ForgettingConfig": ("myrm_agent_harness.toolkits.memory.strategies.forgetting", "ForgettingConfig"),
    "ForgettingResult": ("myrm_agent_harness.toolkits.memory.strategies.forgetting", "ForgettingResult"),
    "ForgettingStrategy": ("myrm_agent_harness.toolkits.memory.strategies.forgetting", "ForgettingStrategy"),
    "HashCacheMetrics": ("myrm_agent_harness.toolkits.memory.strategies.dedup_hash_cache", "HashCacheMetrics"),
    "ImplicitFeedbackResult": ("myrm_agent_harness.toolkits.memory.strategies.implicit_feedback", "ImplicitFeedbackResult"),
    "IncrementalTranscriptParser": ("myrm_agent_harness.toolkits.memory.strategies.incremental_transcript", "IncrementalTranscriptParser"),
    "MemoryExtractor": ("myrm_agent_harness.toolkits.memory.strategies.extractor", "MemoryExtractor"),
    "MergeAction": ("myrm_agent_harness.toolkits.memory.strategies.conflict_merger", "MergeAction"),
    "MergeRelation": ("myrm_agent_harness.toolkits.memory.strategies.conflict_merger", "MergeRelation"),
    "MergeResult": ("myrm_agent_harness.toolkits.memory.strategies.conflict_merger", "MergeResult"),
    "PatchTargetType": ("myrm_agent_harness.toolkits.memory.strategies.blind_spot", "PatchTargetType"),
    "RetentionScore": ("myrm_agent_harness.toolkits.memory.strategies.forgetting", "RetentionScore"),
    "RoutineMeasurement": ("myrm_agent_harness.toolkits.memory.strategies.behavioral_measurement", "RoutineMeasurement"),
    "SelfIdentityState": ("myrm_agent_harness.toolkits.memory.strategies.distillation_guards", "SelfIdentityState"),
    "SmartDeduplicator": ("myrm_agent_harness.toolkits.memory.strategies.deduplicator", "SmartDeduplicator"),
    "TranscriptIncrementalChunk": ("myrm_agent_harness.toolkits.memory.strategies.incremental_transcript", "TranscriptIncrementalChunk"),
    "TranscriptTurn": ("myrm_agent_harness.toolkits.memory.strategies.incremental_transcript", "TranscriptTurn"),
    "assert_distillable": ("myrm_agent_harness.toolkits.memory.strategies.distillation_guards", "assert_distillable"),
    "assert_has_evidence": ("myrm_agent_harness.toolkits.memory.strategies.distillation_guards", "assert_has_evidence"),
    "check_distillable": ("myrm_agent_harness.toolkits.memory.strategies.distillation_guards", "check_distillable"),
    "classify_relation": ("myrm_agent_harness.toolkits.memory.strategies.conflict_merger", "classify_relation"),
    "compute_routine_measurement": ("myrm_agent_harness.toolkits.memory.strategies.behavioral_measurement", "compute_routine_measurement"),
    "detect_implicit_feedback": ("myrm_agent_harness.toolkits.memory.strategies.implicit_feedback", "detect_implicit_feedback"),
    "extract_blind_spot_patches": ("myrm_agent_harness.toolkits.memory.strategies.blind_spot", "extract_blind_spot_patches"),
    "extract_memories_from_conversation": ("myrm_agent_harness.toolkits.memory.strategies.extractor", "extract_memories_from_conversation"),
    "filter_distillable_messages": ("myrm_agent_harness.toolkits.memory.strategies.distillation_guards", "filter_distillable_messages"),
    "filter_memories_with_evidence": ("myrm_agent_harness.toolkits.memory.strategies.distillation_guards", "filter_memories_with_evidence"),
    "generate_behavioral_profile_candidates": ("myrm_agent_harness.toolkits.memory.strategies.behavioral_measurement", "generate_behavioral_profile_candidates"),
    "is_valid_evidence_reference": ("myrm_agent_harness.toolkits.memory.strategies.distillation_guards", "is_valid_evidence_reference"),
    "merge_evidence_references": ("myrm_agent_harness.toolkits.memory.strategies.conflict_merger", "merge_evidence_references"),
    "merge_memory_candidate": ("myrm_agent_harness.toolkits.memory.strategies.conflict_merger", "merge_memory_candidate"),
    "percentile": ("myrm_agent_harness.toolkits.memory.strategies.behavioral_measurement", "percentile"),
    "plan_memory_corrections": ("myrm_agent_harness.toolkits.memory.strategies.implicit_feedback", "plan_memory_corrections"),
    "run_consolidation": ("myrm_agent_harness.toolkits.memory.strategies.consolidation", "run_consolidation"),
    "should_consolidate": ("myrm_agent_harness.toolkits.memory.strategies.consolidation", "should_consolidate"),
    "ConfidenceEvolutionEngine": ("myrm_agent_harness.toolkits.memory.strategies.merger", "ConfidenceEvolutionEngine"),
    "ConflictItem": ("myrm_agent_harness.toolkits.memory.strategies.merger", "ConflictItem"),
    "DeterministicThreeStateMerger": ("myrm_agent_harness.toolkits.memory.strategies.merger", "DeterministicThreeStateMerger"),
    "DynamicPreferenceFitter": ("myrm_agent_harness.toolkits.memory.strategies.dynamic_preference", "DynamicPreferenceFitter"),
    "DynamicPreferenceVector": ("myrm_agent_harness.toolkits.memory.strategies.dynamic_preference", "DynamicPreferenceVector"),
    "FeedbackAction": ("myrm_agent_harness.toolkits.memory.strategies.dynamic_preference", "FeedbackAction"),
    "GravityDecayConfig": ("myrm_agent_harness.toolkits.memory.strategies.gravity_decay", "GravityDecayConfig"),
    "GravityDecayScorer": ("myrm_agent_harness.toolkits.memory.strategies.gravity_decay", "GravityDecayScorer"),
    "MergeDecision": ("myrm_agent_harness.toolkits.memory.strategies.merger", "MergeDecision"),
    "MergeState": ("myrm_agent_harness.toolkits.memory.strategies.merger", "MergeState"),
    "MinimalOverwritePipeline": ("myrm_agent_harness.toolkits.memory.strategies.sparse_mutation", "MinimalOverwritePipeline"),
    "PreferenceDimension": ("myrm_agent_harness.toolkits.memory.strategies.dynamic_preference", "PreferenceDimension"),
    "SemanticSlot": ("myrm_agent_harness.toolkits.memory.strategies.sparse_types", "SemanticSlot"),
    "SemanticSlotParser": ("myrm_agent_harness.toolkits.memory.strategies.sparse_parser", "SemanticSlotParser"),
    "SlotAction": ("myrm_agent_harness.toolkits.memory.strategies.sparse_types", "SlotAction"),
    "SlotKind": ("myrm_agent_harness.toolkits.memory.strategies.sparse_types", "SlotKind"),
    "SparseMaskItem": ("myrm_agent_harness.toolkits.memory.strategies.sparse_types", "SparseMaskItem"),
    "SparseMutationResult": ("myrm_agent_harness.toolkits.memory.strategies.sparse_types", "SparseMutationResult"),
    "SparseSemanticMaskGenerator": ("myrm_agent_harness.toolkits.memory.strategies.sparse_mutation", "SparseSemanticMaskGenerator"),
    "apply_sparse_mutation": ("myrm_agent_harness.toolkits.memory.strategies.sparse_mutation", "apply_sparse_mutation"),
    "compute_gravity_decay": ("myrm_agent_harness.toolkits.memory.strategies.gravity_decay", "compute_gravity_decay"),
    "CriticalEntity": ("myrm_agent_harness.toolkits.memory.strategies.named_entity_guard", "CriticalEntity"),
    "CriticalEntityType": ("myrm_agent_harness.toolkits.memory.strategies.named_entity_guard", "CriticalEntityType"),
    "NamedEntityGuard": ("myrm_agent_harness.toolkits.memory.strategies.named_entity_guard", "NamedEntityGuard"),
    "NamedEntityGuardVerdict": ("myrm_agent_harness.toolkits.memory.strategies.named_entity_guard", "NamedEntityGuardVerdict"),
}

__all__ = [
    "BehavioralMessage",
    "BehavioralStatsOptions",
    "BlindSpotCandidate",
    "BlindSpotKnowledgePatch",
    "BlindSpotReport",
    "ConflictDetail",
    "ConsolidationStats",
    "CorrectionAction",
    "CorrectionProposal",
    "DeduplicationDecision",
    "DistillationCandidate",
    "DistillationGuardRejectionError",
    "DistillationGuardResult",
    "DistillationOrigin",
    "DistillationRejectionCode",
    "EvidenceReference",
    "ExactFactClassifier",
    "ExtractedMemory",
    "CleanReductionResult",
    "CleanTranscriptReducer",
    "CleanTurn",
    "clean_reduce_transcript",
    "ExtractionConfig",
    "ExtractionResult",
    "ForgettingConfig",
    "ForgettingResult",
    "ForgettingStrategy",
    "HashCacheMetrics",
    "ImplicitFeedbackResult",
    "IncrementalTranscriptParser",
    "MemoryExtractor",
    "MergeAction",
    "MergeRelation",
    "MergeResult",
    "PatchTargetType",
    "RetentionScore",
    "RoutineMeasurement",
    "SelfIdentityState",
    "SmartDeduplicator",
    "TranscriptIncrementalChunk",
    "TranscriptTurn",
    "assert_distillable",
    "assert_has_evidence",
    "check_distillable",
    "classify_relation",
    "compute_routine_measurement",
    "detect_implicit_feedback",
    "extract_blind_spot_patches",
    "extract_memories_from_conversation",
    "filter_distillable_messages",
    "filter_memories_with_evidence",
    "generate_behavioral_profile_candidates",
    "is_valid_evidence_reference",
    "merge_evidence_references",
    "merge_memory_candidate",
    "percentile",
    "plan_memory_corrections",
    "run_consolidation",
    "should_consolidate",
    "ConfidenceEvolutionEngine",
    "ConflictItem",
    "DeterministicThreeStateMerger",
    "DynamicPreferenceFitter",
    "DynamicPreferenceVector",
    "FeedbackAction",
    "GravityDecayConfig",
    "GravityDecayScorer",
    "MergeDecision",
    "MergeState",
    "MinimalOverwritePipeline",
    "PreferenceDimension",
    "SemanticSlot",
    "SemanticSlotParser",
    "SlotAction",
    "SlotKind",
    "SparseMaskItem",
    "SparseMutationResult",
    "SparseSemanticMaskGenerator",
    "apply_sparse_mutation",
    "compute_gravity_decay",
    "CriticalEntity",
    "CriticalEntityType",
    "NamedEntityGuard",
    "NamedEntityGuardVerdict",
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
