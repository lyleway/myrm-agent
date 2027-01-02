"""[INPUT]
- .enums::BlockKind / TaskEventKind / TaskExecutionOutcome / TaskRunOutcome / VerificationOutcome (POS: 看板枚举)
- （标准库 dataclasses / datetime）

[OUTPUT]
- 任务的声明、运行、事件、校验与执行结果，以及超时异常

[POS]
`kanban/types/` 的运行记录层：任务被认领、执行、留痕与收尾时产生的值对象；任务、看板与依赖边在 `models.py`。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from .enums import BlockKind, TaskEventKind, TaskExecutionOutcome, TaskRunOutcome, VerificationOutcome


@dataclass(frozen=True, slots=True)
class TaskClaim:
    """Worker ownership record for an in-progress task."""

    task_id: str
    worker_id: str
    claimed_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class TaskRun:
    """Independent record per execution attempt.

    Each time the dispatcher claims and executes a task, a new TaskRun
    is created.  This preserves full history across retries: per-run
    duration, error, summary, and worker identity.
    """

    run_id: str
    task_id: str
    worker_id: str
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    ended_at: datetime | None = None
    outcome: TaskRunOutcome | None = None
    summary: str = ""
    error: str = ""
    metadata: dict[str, object] = field(default_factory=dict)
    token_usage: dict[str, int] | None = None
    cost_usd: float | None = None

    @property
    def is_finished(self) -> bool:
        return self.outcome is not None

    @property
    def duration_seconds(self) -> float | None:
        if self.ended_at and self.started_at:
            return (self.ended_at - self.started_at).total_seconds()
        return None

    def to_dict(self) -> dict[str, object]:
        return {
            "run_id": self.run_id,
            "task_id": self.task_id,
            "worker_id": self.worker_id,
            "started_at": self.started_at.isoformat(),
            "ended_at": self.ended_at.isoformat() if self.ended_at else None,
            "outcome": self.outcome.value if self.outcome else None,
            "summary": self.summary,
            "error": self.error,
            "duration_seconds": self.duration_seconds,
            "metadata": self.metadata,
            "token_usage": self.token_usage,
            "cost_usd": self.cost_usd,
        }


@dataclass(frozen=True)
class TaskEvent:
    """Persistent lifecycle event for audit and catch-up."""

    event_id: int
    task_id: str
    kind: TaskEventKind
    payload: dict[str, object] | None = None
    run_id: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def to_dict(self) -> dict[str, object]:
        return {
            "event_id": self.event_id,
            "task_id": self.task_id,
            "kind": self.kind.value,
            "payload": self.payload,
            "run_id": self.run_id,
            "created_at": self.created_at.isoformat(),
        }


@dataclass
class VerificationResult:
    """The outcome of evaluating a single task-completion criterion."""

    passed: bool
    reason: str | None = None
    error_logs: str | None = None
    comments: list[dict[str, object]] = field(default_factory=list)
    outcome: VerificationOutcome | None = None
    evidence: list[dict[str, object]] = field(default_factory=list)
    retryable: bool = True

    @property
    def resolved_outcome(self) -> VerificationOutcome:
        """Explicit outcome when set; legacy callers infer pass/fail from ``passed``."""
        if self.outcome is not None:
            return self.outcome
        if self.passed:
            return VerificationOutcome.PASSED
        return VerificationOutcome.QUALITY_FAILED

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {"passed": self.passed}
        if self.reason:
            data["reason"] = self.reason
        if self.error_logs:
            data["error_logs"] = self.error_logs
        if self.comments:
            data["comments"] = self.comments
        if self.outcome is not None:
            data["outcome"] = self.outcome.value
        if self.evidence:
            data["evidence"] = self.evidence
        data["retryable"] = self.retryable
        return data


@dataclass(frozen=True, slots=True)
class TaskExecutionResult:
    """Detailed execution result returned by a TaskRunner.

    Allows runners (such as goal-mode runners) to explicitly signal
    success, intentional blockage (human review/wait/budget pause), or failure
    without relying on boolean ambiguity or database state side-effects.
    """

    outcome: TaskExecutionOutcome
    message: str = ""
    block_kind: BlockKind | None = None
    blocked_reason: str | None = None
    scheduled_until: datetime | None = None
    metadata_patch: dict[str, object] = field(default_factory=dict)

    @property
    def is_success(self) -> bool:
        return self.outcome == TaskExecutionOutcome.SUCCESS

    @property
    def is_blocked(self) -> bool:
        return self.outcome == TaskExecutionOutcome.BLOCKED

    @classmethod
    def success(cls, summary: str, metadata_patch: dict[str, object] | None = None) -> TaskExecutionResult:
        return cls(
            outcome=TaskExecutionOutcome.SUCCESS,
            message=summary,
            metadata_patch=metadata_patch or {},
        )

    @classmethod
    def blocked(
        cls,
        reason: str,
        *,
        block_kind: BlockKind = BlockKind.HUMAN,
        scheduled_until: datetime | None = None,
        metadata_patch: dict[str, object] | None = None,
    ) -> TaskExecutionResult:
        return cls(
            outcome=TaskExecutionOutcome.BLOCKED,
            message=reason,
            block_kind=block_kind,
            blocked_reason=reason,
            scheduled_until=scheduled_until,
            metadata_patch=metadata_patch or {},
        )

    @classmethod
    def failure(cls, error: str, metadata_patch: dict[str, object] | None = None) -> TaskExecutionResult:
        return cls(
            outcome=TaskExecutionOutcome.FAILURE,
            message=error,
            metadata_patch=metadata_patch or {},
        )


class TaskTimeoutError(Exception):
    """Raised when a task exceeds its max_runtime_seconds.

    Carries elapsed and limit info so the dispatcher can emit a
    TIMED_OUT event with audit-grade payload.
    """

    def __init__(
        self,
        task_id: str,
        elapsed_seconds: float,
        limit_seconds: int,
    ) -> None:
        self.task_id = task_id
        self.elapsed_seconds = elapsed_seconds
        self.limit_seconds = limit_seconds
        super().__init__(f"Task {task_id[:8]} timed out after {elapsed_seconds:.0f}s (limit {limit_seconds}s)")
