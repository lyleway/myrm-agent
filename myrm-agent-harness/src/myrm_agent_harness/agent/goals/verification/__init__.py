"""Verification module for goal completion logic.

[INPUT]
- .gatekeeper::VerificationGatekeeper (POS: Orchestrator)
- .base::VerificationResult, AggregatedVerificationResult (POS: Result types)

[OUTPUT]
- VerificationGatekeeper
- VerificationResult
- AggregatedVerificationResult
- VerificationEvidence

[POS]
Exports verification entry points for use in goal_agent_tools.
"""

from myrm_agent_harness.agent.goals.verification.base import (
    AggregatedVerificationResult,
    ReviewComment,
    ReviewSeverity,
    VerificationEvidence,
    VerificationResult,
)
from myrm_agent_harness.agent.goals.verification.fault_attribution import (
    FaultAttribution,
    FaultCategory,
    FaultClassificationResult,
    FaultKind,
    classify_execution_fault,
    classify_fault,
)
from myrm_agent_harness.agent.goals.verification.gatekeeper import (
    VerificationGatekeeper,
)

__all__ = [
    "AggregatedVerificationResult",
    "FaultAttribution",
    "FaultCategory",
    "FaultClassificationResult",
    "FaultKind",
    "ReviewComment",
    "ReviewSeverity",
    "VerificationEvidence",
    "VerificationGatekeeper",
    "VerificationResult",
    "classify_execution_fault",
    "classify_fault",
]
