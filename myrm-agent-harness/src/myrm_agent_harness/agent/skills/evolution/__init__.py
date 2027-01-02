"""Skill Evolution System - Framework Layer.

Provides out-of-the-box skill self-evolution capabilities for myrm-agent-harness.

Core features:
- FIX evolution: auto-repair a skill a failed run was attributed to
- DERIVED evolution: rewrite a skill from user feedback
- Two-phase screener: cooldown, then an LLM check that the failure is a skill defect
- Rejection tracking: the screener's verdicts and the reasons a user gave when rejecting a proposal
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.skills.evolution.core.engine import SkillEvolutionEngine
    from myrm_agent_harness.agent.skills.evolution.core.proposal_builder import ProposalBuilder
    from myrm_agent_harness.agent.skills.evolution.core.skill_on_disk import skill_from_disk
    from myrm_agent_harness.agent.skills.evolution.core.types import (
        EvolutionLayer,
        EvolutionProposal,
        EvolutionRequest,
        EvolutionType,
        FailurePathology,
        SkillLineage,
        SkillRecord,
        SkillVerificationType,
        VerificationProof,
    )
    from myrm_agent_harness.agent.skills.evolution.db.store import SkillStore
    from myrm_agent_harness.agent.skills.evolution.execution.dependency import (
        SkillDependencyTracker,
        get_dependency_tracker,
    )
    from myrm_agent_harness.agent.skills.evolution.execution.evaluator import BatchEvaluator
    from myrm_agent_harness.agent.skills.evolution.infra.integration import (
        EvolutionIntegration,
        enable_skill_evolution,
        get_global_evolution_integration,
    )
    from myrm_agent_harness.agent.skills.evolution.infra.queue import EvolutionQueue, QueuePriority, get_evolution_queue
    from myrm_agent_harness.agent.skills.evolution.pipeline.screener import EvolutionScreener, ScreeningResult
    from myrm_agent_harness.agent.skills.evolution.pipeline.trace_analyzer import TraceAnalyzer
    from myrm_agent_harness.agent.skills.evolution.pipeline.variant_generator import VariantGenerator

_EXPORTS: dict[str, tuple[str, str]] = {
    "BatchEvaluator": ("myrm_agent_harness.agent.skills.evolution.execution.evaluator", "BatchEvaluator"),
    "EvolutionIntegration": ("myrm_agent_harness.agent.skills.evolution.infra.integration", "EvolutionIntegration"),
    "EvolutionProposal": ("myrm_agent_harness.agent.skills.evolution.core.types", "EvolutionProposal"),
    "EvolutionQueue": ("myrm_agent_harness.agent.skills.evolution.infra.queue", "EvolutionQueue"),
    "EvolutionRequest": ("myrm_agent_harness.agent.skills.evolution.core.types", "EvolutionRequest"),
    "EvolutionScreener": ("myrm_agent_harness.agent.skills.evolution.pipeline.screener", "EvolutionScreener"),
    "EvolutionLayer": ("myrm_agent_harness.agent.skills.evolution.core.types", "EvolutionLayer"),
    "EvolutionType": ("myrm_agent_harness.agent.skills.evolution.core.types", "EvolutionType"),
    "FailurePathology": ("myrm_agent_harness.agent.skills.evolution.core.types", "FailurePathology"),
    "SkillVerificationType": ("myrm_agent_harness.agent.skills.evolution.core.types", "SkillVerificationType"),
    "VerificationProof": ("myrm_agent_harness.agent.skills.evolution.core.types", "VerificationProof"),
    "ProposalBuilder": ("myrm_agent_harness.agent.skills.evolution.core.proposal_builder", "ProposalBuilder"),
    "QueuePriority": ("myrm_agent_harness.agent.skills.evolution.infra.queue", "QueuePriority"),
    "ScreeningResult": ("myrm_agent_harness.agent.skills.evolution.pipeline.screener", "ScreeningResult"),
    "SkillDependencyTracker": ("myrm_agent_harness.agent.skills.evolution.execution.dependency", "SkillDependencyTracker"),
    "SkillEvolutionEngine": ("myrm_agent_harness.agent.skills.evolution.core.engine", "SkillEvolutionEngine"),
    "SkillLineage": ("myrm_agent_harness.agent.skills.evolution.core.types", "SkillLineage"),
    "SkillRecord": ("myrm_agent_harness.agent.skills.evolution.core.types", "SkillRecord"),
    "SkillStore": ("myrm_agent_harness.agent.skills.evolution.db.store", "SkillStore"),
    "TraceAnalyzer": ("myrm_agent_harness.agent.skills.evolution.pipeline.trace_analyzer", "TraceAnalyzer"),
    "VariantGenerator": ("myrm_agent_harness.agent.skills.evolution.pipeline.variant_generator", "VariantGenerator"),
    "enable_skill_evolution": ("myrm_agent_harness.agent.skills.evolution.infra.integration", "enable_skill_evolution"),
    "get_dependency_tracker": ("myrm_agent_harness.agent.skills.evolution.execution.dependency", "get_dependency_tracker"),
    "get_evolution_queue": ("myrm_agent_harness.agent.skills.evolution.infra.queue", "get_evolution_queue"),
    "get_global_evolution_integration": ("myrm_agent_harness.agent.skills.evolution.infra.integration", "get_global_evolution_integration"),
    "skill_from_disk": ("myrm_agent_harness.agent.skills.evolution.core.skill_on_disk", "skill_from_disk"),
}

__all__ = [
    "BatchEvaluator",
    "EvolutionIntegration",
    "EvolutionProposal",
    "EvolutionQueue",
    "EvolutionRequest",
    "EvolutionScreener",
    "EvolutionLayer",
    "EvolutionType",
    "FailurePathology",
    "SkillVerificationType",
    "VerificationProof",
    "ProposalBuilder",
    "QueuePriority",
    "ScreeningResult",
    "SkillDependencyTracker",
    "SkillEvolutionEngine",
    "SkillLineage",
    "SkillRecord",
    "SkillStore",
    "TraceAnalyzer",
    "VariantGenerator",
    "enable_skill_evolution",
    "get_dependency_tracker",
    "get_evolution_queue",
    "get_global_evolution_integration",
    "skill_from_disk",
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
