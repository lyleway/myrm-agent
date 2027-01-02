"""Completion guard subsystem — finish gate, verification, and deliverable checks.

[INPUT]
- .completion_guard::CompletionGuard, classify_verification, reset_completion_guard, build_checklist, is_mutating_tool, attach_disclosure_to_event (POS: the finish gate package: gate, checklist, verification classifier, tool safety, per-turn disclosure)
- .deliverable::stage_unwritten_deliverables, StagedArtifactMeta, DeliverableConfidenceTier, DeliverableTierEvidence, DeliverableTierMetadata, resolve_deliverable_tier, UnwrittenDeliverable, check_deliverable_write_claim, check_unwritten_deliverables (POS: deliverables: staging, evidence tier, unwritten-deliverable checks)
- .execution_claim::check_execution_claim (POS: completion-claim grounding against this run's tool records)
- .query_grounding_verifier::check_query_grounding_claim, detect_entity_query_intent, has_successful_query_evidence (POS: query grounding verification)

[OUTPUT]
- CompletionGuard, build_checklist, classify_verification, is_mutating_tool, resolve_deliverable_tier, check_query_grounding_claim, check_execution_claim, attach_disclosure_to_event, stage_unwritten_deliverables

[POS]
Completion Guard 完成门禁子系统入口。确保智能体在具备验证、交付物证据与实体接地证据的前提下安全结束。
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.middlewares.completion.completion_guard import (
        CompletionGuard,
        attach_disclosure_to_event,
        build_checklist,
        classify_verification,
        is_mutating_tool,
        reset_completion_guard,
    )
    from myrm_agent_harness.agent.middlewares.completion.deliverable import (
        DeliverableConfidenceTier,
        DeliverableTierEvidence,
        DeliverableTierMetadata,
        StagedArtifactMeta,
        UnwrittenDeliverable,
        check_deliverable_write_claim,
        check_unwritten_deliverables,
        resolve_deliverable_tier,
        stage_unwritten_deliverables,
    )
    from myrm_agent_harness.agent.middlewares.completion.execution_claim import check_execution_claim
    from myrm_agent_harness.agent.middlewares.completion.query_grounding_verifier import (
        check_query_grounding_claim,
        detect_entity_query_intent,
        has_successful_query_evidence,
        is_honest_negative_or_clarification,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "CompletionGuard": ("myrm_agent_harness.agent.middlewares.completion.completion_guard", "CompletionGuard"),
    "DeliverableConfidenceTier": ("myrm_agent_harness.agent.middlewares.completion.deliverable", "DeliverableConfidenceTier"),
    "DeliverableTierEvidence": ("myrm_agent_harness.agent.middlewares.completion.deliverable", "DeliverableTierEvidence"),
    "DeliverableTierMetadata": ("myrm_agent_harness.agent.middlewares.completion.deliverable", "DeliverableTierMetadata"),
    "StagedArtifactMeta": ("myrm_agent_harness.agent.middlewares.completion.deliverable", "StagedArtifactMeta"),
    "UnwrittenDeliverable": ("myrm_agent_harness.agent.middlewares.completion.deliverable", "UnwrittenDeliverable"),
    "attach_disclosure_to_event": ("myrm_agent_harness.agent.middlewares.completion.completion_guard", "attach_disclosure_to_event"),
    "build_checklist": ("myrm_agent_harness.agent.middlewares.completion.completion_guard", "build_checklist"),
    "check_deliverable_write_claim": ("myrm_agent_harness.agent.middlewares.completion.deliverable", "check_deliverable_write_claim"),
    "check_execution_claim": ("myrm_agent_harness.agent.middlewares.completion.execution_claim", "check_execution_claim"),
    "check_query_grounding_claim": ("myrm_agent_harness.agent.middlewares.completion.query_grounding_verifier", "check_query_grounding_claim"),
    "check_unwritten_deliverables": ("myrm_agent_harness.agent.middlewares.completion.deliverable", "check_unwritten_deliverables"),
    "classify_verification": ("myrm_agent_harness.agent.middlewares.completion.completion_guard", "classify_verification"),
    "detect_entity_query_intent": ("myrm_agent_harness.agent.middlewares.completion.query_grounding_verifier", "detect_entity_query_intent"),
    "has_successful_query_evidence": ("myrm_agent_harness.agent.middlewares.completion.query_grounding_verifier", "has_successful_query_evidence"),
    "is_honest_negative_or_clarification": ("myrm_agent_harness.agent.middlewares.completion.query_grounding_verifier", "is_honest_negative_or_clarification"),
    "is_mutating_tool": ("myrm_agent_harness.agent.middlewares.completion.completion_guard", "is_mutating_tool"),
    "reset_completion_guard": ("myrm_agent_harness.agent.middlewares.completion.completion_guard", "reset_completion_guard"),
    "resolve_deliverable_tier": ("myrm_agent_harness.agent.middlewares.completion.deliverable", "resolve_deliverable_tier"),
    "stage_unwritten_deliverables": ("myrm_agent_harness.agent.middlewares.completion.deliverable", "stage_unwritten_deliverables"),
}

__all__ = [
    "CompletionGuard",
    "DeliverableConfidenceTier",
    "DeliverableTierEvidence",
    "DeliverableTierMetadata",
    "StagedArtifactMeta",
    "UnwrittenDeliverable",
    "attach_disclosure_to_event",
    "build_checklist",
    "check_deliverable_write_claim",
    "check_execution_claim",
    "check_query_grounding_claim",
    "check_unwritten_deliverables",
    "classify_verification",
    "detect_entity_query_intent",
    "has_successful_query_evidence",
    "is_honest_negative_or_clarification",
    "is_mutating_tool",
    "reset_completion_guard",
    "resolve_deliverable_tier",
    "stage_unwritten_deliverables",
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
