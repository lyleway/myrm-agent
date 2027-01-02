"""Completion-verification recovery loop and snapshot guards for the kanban dispatcher.

[INPUT]
- .protocols::CompletionVerifier, KanbanStore (POS: persistence and verification protocols)
- .types::KanbanTask, TaskStatus, VerificationOutcome, VerificationResult (POS: domain types and outcome classification)

[OUTPUT]
- VERIFICATION_TIMEOUT_SECONDS / VERIFICATION_JUDGE_RETRY_LIMIT / VERIFICATION_JUDGE_RETRY_DELAY_SECONDS
- VerificationSnapshot, capture_task_snapshot, current_task_for_snapshot, task_snapshot_current
- VerificationLoopResult, run_verification_with_recovery, verification_record, verification_timeout_seconds

[POS]
Verifier-recovery helper of the kanban dispatcher: runs each verifier call inside one fresh ``verification_cycle``
context (so shell-result reuse never crosses worker runs), bounds the outer call by the judge timeout plus each
configured shell criterion's own timeout, classifies unconfigured / quality-failed / judge-unavailable endings,
retries only the unavailable judge path within a bounded attempt budget, and fails closed when the semantic
task/run snapshot changes while verification is in flight.
"""

from __future__ import annotations

import asyncio
import copy
from contextlib import ExitStack
from dataclasses import dataclass
from types import TracebackType
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from myrm_agent_harness.toolkits.kanban.types import (
    KanbanTask,
    TaskStatus,
    VerificationOutcome,
    VerificationResult,
)

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.kanban.protocols import CompletionVerifier, KanbanStore

VERIFICATION_TIMEOUT_SECONDS = 60.0
VERIFICATION_JUDGE_RETRY_LIMIT = 2
VERIFICATION_JUDGE_RETRY_DELAY_SECONDS = 0.05


@runtime_checkable
class _VerificationCycle(Protocol):
    """Context-manager shape optionally exposed by a verifier to scope per-run caches."""

    def __enter__(self) -> object: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> bool | None: ...


def _enter_verification_cycle(stack: ExitStack, verifier: CompletionVerifier) -> None:
    factory: object = getattr(verifier, "verification_cycle", None)
    if not callable(factory):
        return
    candidate: object = factory()
    if isinstance(candidate, _VerificationCycle):
        stack.enter_context(candidate)


@dataclass(frozen=True, slots=True)
class VerificationSnapshot:
    """The task/run state that determines whether a verification result still applies."""

    status: TaskStatus
    result: str
    completion_criteria: object
    workspace_path: str | None
    branch: str | None
    extra_repos: tuple[str, ...]
    agent_id: str | None
    external_agent: str | None


def capture_task_snapshot(task: KanbanTask) -> VerificationSnapshot:
    """Freeze only verification-relevant fields so unrelated edits are preserved."""
    return VerificationSnapshot(
        status=task.status,
        result=task.result,
        completion_criteria=copy.deepcopy(task.metadata.get("completion_criteria")),
        workspace_path=task.workspace_path,
        branch=task.branch,
        extra_repos=tuple(task.extra_repos),
        agent_id=task.agent_id,
        external_agent=task.external_agent,
    )


async def current_task_for_snapshot(
    store: KanbanStore,
    task_id: str,
    run_id: str,
    snapshot: VerificationSnapshot,
) -> KanbanTask | None:
    """Return the fresh task only when its semantic snapshot and active run are still the same."""
    current = await store.get_task(task_id)
    if current is None or current.status != TaskStatus.RUNNING:
        return None
    if capture_task_snapshot(current) != snapshot:
        return None
    runs = await store.list_runs(task_id)
    if not any(run.run_id == run_id and not run.is_finished for run in runs):
        return None
    return current


async def task_snapshot_current(
    store: KanbanStore,
    task_id: str,
    run_id: str,
    snapshot: VerificationSnapshot,
) -> bool:
    """True only when the task is still the same RUNNING semantic snapshot and ``run_id`` is still active."""
    return await current_task_for_snapshot(store, task_id, run_id, snapshot) is not None


@dataclass(frozen=True, slots=True)
class VerificationLoopResult:
    """Result of the bounded verification loop, including staleness and fault classification."""

    result: VerificationResult
    attempts: int
    snapshot: VerificationSnapshot
    stale: bool = False
    judge_fault: bool = False


def verification_timeout_seconds(task: KanbanTask) -> float:
    """Outer wait_for budget: judge timeout plus each configured shell criterion's own timeout."""
    raw = task.metadata.get("completion_criteria")
    shell_budget = 0.0
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict) or item.get("type") != "shell":
                continue
            raw_timeout = item.get("timeout_seconds", 60)
            valid = isinstance(raw_timeout, int) and not isinstance(raw_timeout, bool) and raw_timeout > 0
            shell_budget += float(raw_timeout) if valid else 60.0
    return VERIFICATION_TIMEOUT_SECONDS + shell_budget


def _unavailable_result(reason: str, error_logs: str) -> VerificationResult:
    return VerificationResult(
        passed=False,
        outcome=VerificationOutcome.JUDGE_UNAVAILABLE,
        reason=reason,
        error_logs=error_logs,
        retryable=True,
    )


def verification_outcome(verification: object) -> VerificationOutcome:
    """Resolve explicit outcome; infer from ``passed`` for legacy goal-shaped results."""
    raw_outcome = getattr(verification, "outcome", None)
    if isinstance(raw_outcome, VerificationOutcome):
        return raw_outcome
    if isinstance(raw_outcome, str):
        try:
            return VerificationOutcome(raw_outcome)
        except ValueError:
            pass
    if bool(getattr(verification, "passed", False)):
        return VerificationOutcome.PASSED
    if bool(getattr(verification, "parse_failed", False)):
        return VerificationOutcome.JUDGE_UNAVAILABLE
    return VerificationOutcome.QUALITY_FAILED


def verification_is_retryable(verification: object) -> bool:
    raw = getattr(verification, "retryable", True)
    return raw if isinstance(raw, bool) else True


def verification_evidence(verification: object) -> list[dict[str, object]]:
    raw = getattr(verification, "evidence", ())
    if not isinstance(raw, (list, tuple)):
        return []
    items: list[dict[str, object]] = []
    for entry in raw:
        if isinstance(entry, dict):
            items.append(dict(entry))
            continue
        to_dict = getattr(entry, "to_dict", None)
        if callable(to_dict):
            converted = to_dict()
            if isinstance(converted, dict):
                items.append(dict(converted))
    return items


async def run_verification_with_recovery(
    store: KanbanStore,
    verifier: CompletionVerifier,
    task: KanbanTask,
    result: str,
    run_id: str,
) -> VerificationLoopResult:
    """Run ``verifier`` with a per-run cache cycle, bounded judge retries and stale-snapshot protection."""
    snapshot = capture_task_snapshot(task)
    attempts = 0
    judge_fault = False

    with ExitStack() as stack:
        _enter_verification_cycle(stack, verifier)
        while True:
            attempts += 1
            budget = verification_timeout_seconds(task)
            try:
                verification = await asyncio.wait_for(
                    verifier.verify(task, result),
                    timeout=budget,
                )
            except TimeoutError:
                verification = _unavailable_result(
                    "Verification judge timed out",
                    f"Verification exceeded {budget:.1f}s",
                )
                judge_fault = True
            except Exception as exc:
                verification = _unavailable_result(f"Verification error: {exc}", str(exc))
                judge_fault = True

            outcome = verification_outcome(verification)
            if outcome == VerificationOutcome.JUDGE_UNAVAILABLE and not verification_is_retryable(verification):
                current = await current_task_for_snapshot(store, task.task_id, run_id, snapshot)
                return VerificationLoopResult(
                    verification,
                    attempts,
                    snapshot,
                    stale=current is None,
                    judge_fault=True,
                )

            if outcome == VerificationOutcome.JUDGE_UNAVAILABLE:
                judge_fault = True
                if attempts <= VERIFICATION_JUDGE_RETRY_LIMIT:
                    if VERIFICATION_JUDGE_RETRY_DELAY_SECONDS > 0:
                        await asyncio.sleep(VERIFICATION_JUDGE_RETRY_DELAY_SECONDS)
                    if await current_task_for_snapshot(store, task.task_id, run_id, snapshot) is None:
                        return VerificationLoopResult(verification, attempts, snapshot, stale=True, judge_fault=True)
                    continue

            current = await current_task_for_snapshot(store, task.task_id, run_id, snapshot)
            return VerificationLoopResult(
                verification,
                attempts,
                snapshot,
                stale=current is None,
                judge_fault=judge_fault or outcome == VerificationOutcome.JUDGE_UNAVAILABLE,
            )


def verification_record(
    verification: object,
    *,
    attempts: int,
    judge_fault: bool,
) -> dict[str, object]:
    """Serialize the persisted verification record (outcome, conditions, evidence)."""
    reason = getattr(verification, "reason", None)
    return {
        "outcome": verification_outcome(verification).value,
        "passed": bool(getattr(verification, "passed", False)),
        "reason": reason if isinstance(reason, str) else "",
        "attempts": attempts,
        "judge_fault": judge_fault,
        "retryable": verification_is_retryable(verification),
        "evidence": verification_evidence(verification),
    }
