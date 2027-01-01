"""Public surface of the skill evolution core package.

[INPUT]
- agent.skills.evolution.core.types::EvolutionLayer, EvolutionProposal, EvolutionRequest,
  EvolutionType, FailurePathology, SkillLineage, SkillRecord, SkillVerificationType, VerificationProof
  (POS: 技能演化数据契约层)

[OUTPUT]
- The evolution proposal/lineage type contracts

[POS]
Public surface of the skill evolution core. Import from here rather than from the internal
modules so the module layout can evolve without breaking callers.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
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

_EXPORTS: dict[str, tuple[str, str]] = {
    "EvolutionLayer": ("myrm_agent_harness.agent.skills.evolution.core.types", "EvolutionLayer"),
    "EvolutionProposal": ("myrm_agent_harness.agent.skills.evolution.core.types", "EvolutionProposal"),
    "EvolutionRequest": ("myrm_agent_harness.agent.skills.evolution.core.types", "EvolutionRequest"),
    "EvolutionType": ("myrm_agent_harness.agent.skills.evolution.core.types", "EvolutionType"),
    "FailurePathology": ("myrm_agent_harness.agent.skills.evolution.core.types", "FailurePathology"),
    "SkillLineage": ("myrm_agent_harness.agent.skills.evolution.core.types", "SkillLineage"),
    "SkillRecord": ("myrm_agent_harness.agent.skills.evolution.core.types", "SkillRecord"),
    "SkillVerificationType": ("myrm_agent_harness.agent.skills.evolution.core.types", "SkillVerificationType"),
    "VerificationProof": ("myrm_agent_harness.agent.skills.evolution.core.types", "VerificationProof"),
}

__all__ = [
    "EvolutionLayer",
    "EvolutionProposal",
    "EvolutionRequest",
    "EvolutionType",
    "FailurePathology",
    "SkillLineage",
    "SkillRecord",
    "SkillVerificationType",
    "VerificationProof",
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
