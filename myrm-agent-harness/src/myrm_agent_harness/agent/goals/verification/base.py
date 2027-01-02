"""Verification protocols and base classes for Goal acceptance criteria.

[INPUT]
- GoalProvider protocol from protocols.py (optional semantic context).

[OUTPUT]
- ReviewSeverity: Enum for verification comment severity levels (CRITICAL, WARNING, INFO).
- ReviewComment: Dataclass representing a structured review comment thread item.
- VerificationEvidence: Dataclass binding one criterion verdict to repo/version/commit/directory context.
- VerificationResult: Dataclass representing the outcome of a single verification criterion.
- AggregatedVerificationResult: Aggregated result preserving per-criterion details.
- BaseCriterion: Abstract base class for all acceptance criteria.

[POS]
Defines the core interfaces for the Goal Acceptance Gatekeeper and review comment SSOT.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.goals.protocols import GoalProvider


class ReviewSeverity(StrEnum):
    """Severity tier for verification review comments."""

    CRITICAL = "critical"  # Blocking failure: test crash, syntax error, missing required outcome
    WARNING = "warning"  # Non-blocking issue: code smell, suboptimal implementation
    INFO = "info"  # Observational feedback: styling hint, optional suggestion


@dataclass(slots=True)
class ReviewComment:
    """A structured review feedback item linked to a verification criterion or artifact."""

    message: str
    severity: ReviewSeverity = ReviewSeverity.CRITICAL
    target_path: str | None = None
    line_range: str | None = None
    fix_suggestion: str | None = None
    id: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Serialize review comment for metadata persistence and SSE transport."""
        result: dict[str, object] = {
            "message": self.message,
            "severity": (self.severity.value if isinstance(self.severity, ReviewSeverity) else str(self.severity)),
        }
        if self.target_path:
            result["target_path"] = self.target_path
        if self.line_range:
            result["line_range"] = self.line_range
        if self.fix_suggestion:
            result["fix_suggestion"] = self.fix_suggestion
        if self.id:
            result["id"] = self.id
        return result

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> ReviewComment:
        """Construct a ReviewComment from a dictionary."""
        raw_sev = str(data.get("severity", "critical")).lower()
        severity = ReviewSeverity.CRITICAL
        for item in ReviewSeverity:
            if item.value == raw_sev:
                severity = item
                break

        return cls(
            message=str(data.get("message", "")),
            severity=severity,
            target_path=str(data["target_path"]) if data.get("target_path") else None,
            line_range=str(data["line_range"]) if data.get("line_range") else None,
            fix_suggestion=(str(data["fix_suggestion"]) if data.get("fix_suggestion") else None),
            id=str(data["id"]) if data.get("id") else None,
        )


@dataclass(frozen=True, slots=True)
class VerificationEvidence:
    """One criterion evaluation record bound to the repo/version/directory it ran against."""

    condition: str
    passed: bool
    kind: str = ""
    repo: str | None = None
    version: str | None = None
    commit: str | None = None
    directory: str | None = None
    detail: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "condition": self.condition,
            "passed": self.passed,
            "kind": self.kind,
            "repo": self.repo,
            "version": self.version,
            "commit": self.commit,
            "directory": self.directory,
            "detail": self.detail,
        }


@dataclass
class VerificationResult:
    """The outcome of evaluating a single acceptance criterion."""

    passed: bool
    criterion_label: str = ""
    reason: str | None = None
    error_logs: str | None = None
    parse_failed: bool = False
    wait: bool = False
    duration_ms: int = 0
    comments: list[ReviewComment] = field(default_factory=list)
    fault_kind: str | None = None
    fault_guidance: str | None = None
    evidence: list[VerificationEvidence] = field(default_factory=list)

    @property
    def is_infra_fault(self) -> bool:
        return self.fault_kind == "INFRA_ENVIRONMENT_FAILURE"

    @property
    def critical_count(self) -> int:
        return sum(1 for c in self.comments if c.severity == ReviewSeverity.CRITICAL)

    @property
    def warning_count(self) -> int:
        return sum(1 for c in self.comments if c.severity == ReviewSeverity.WARNING)

    @property
    def info_count(self) -> int:
        return sum(1 for c in self.comments if c.severity == ReviewSeverity.INFO)

    def to_dict(self) -> dict[str, object]:
        """Serialize for metadata storage and SSE transport."""
        result: dict[str, object] = {
            "label": self.criterion_label,
            "passed": self.passed,
            "duration_ms": self.duration_ms,
        }
        if self.reason:
            result["reason"] = self.reason
        if self.error_logs:
            result["error_logs"] = self.error_logs
        if self.comments:
            result["comments"] = [c.to_dict() for c in self.comments]
        if self.fault_kind:
            result["fault_kind"] = self.fault_kind
        if self.fault_guidance:
            result["fault_guidance"] = self.fault_guidance
        if self.evidence:
            result["evidence"] = [item.to_dict() for item in self.evidence]
        return result


@dataclass
class AggregatedVerificationResult:
    """Aggregated verification outcome preserving per-criterion details."""

    passed: bool
    per_criterion: list[VerificationResult] = field(default_factory=list)

    @property
    def failed_count(self) -> int:
        return sum(1 for r in self.per_criterion if not r.passed)

    @property
    def reason(self) -> str | None:
        """First failure reason or summary."""
        for r in self.per_criterion:
            if not r.passed and r.reason:
                return r.reason
        return None

    @property
    def error_logs(self) -> str | None:
        """Combined error logs from failed criteria."""
        logs = [r.error_logs for r in self.per_criterion if not r.passed and r.error_logs]
        return "\n".join(logs) if logs else None

    @property
    def all_comments(self) -> list[ReviewComment]:
        """Flatten all review comments across criteria."""
        out: list[ReviewComment] = []
        for r in self.per_criterion:
            out.extend(r.comments)
        return out

    def to_dicts(self) -> list[dict[str, object]]:
        """Serialize all per-criterion results for metadata storage."""
        return [r.to_dict() for r in self.per_criterion]

    @property
    def has_infra_fault(self) -> bool:
        """True if any failed criterion was diagnosed as an environment/infrastructure failure."""
        return any(not r.passed and r.is_infra_fault for r in self.per_criterion)

    @property
    def infra_guidance(self) -> str | None:
        """Combined infrastructure fault guidance to instruct agent not to mutate business code."""
        items = [r.fault_guidance for r in self.per_criterion if not r.passed and r.fault_guidance]
        return "\n\n".join(items) if items else None


class BaseCriterion(ABC):
    """Abstract base class for goal acceptance criteria."""

    def __init__(self, **kwargs: object) -> None:
        self.config: dict[str, object] = dict(kwargs)

    @abstractmethod
    async def verify(self, goal_provider: GoalProvider | None = None) -> VerificationResult:
        """Execute the verification logic.

        Args:
            goal_provider: Optional reference to the GoalProvider to delegate evaluations.

        Returns:
            VerificationResult indicating success or failure with details.
        """
        ...

    @classmethod
    @abstractmethod
    def from_dict(cls, data: dict[str, object]) -> BaseCriterion:
        """Create a criterion instance from a dictionary configuration."""
        ...
