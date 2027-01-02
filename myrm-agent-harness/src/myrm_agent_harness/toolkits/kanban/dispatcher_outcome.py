"""Kanban dispatcher outcome handling — success, intentional block, dependent promotion.

[INPUT]
- kanban.types::BlockKind, KanbanTask, TaskEventKind, TaskRunOutcome, TaskStatus, VerificationOutcome (POS: domain types)
- kanban.types::clear_completion_intent, has_completion_intent, take_run_usage (POS: completion-intent metadata helpers; the usage a run left on the stored task)
- kanban.protocols::KanbanStore, CompletionVerifier (POS: persistence and verification protocols)
- kanban.dispatcher_verification::run_verification_with_recovery, task_snapshot_current, verification_record (POS: bounded judge recovery + snapshot guards)

[OUTPUT]
- KanbanDispatcherOutcomeMixin: _handle_success / _handle_blocked / _promote_dependents

[POS]
Outcome pipeline of a finished execution for KanbanDispatcher — completion verification, review submission,
completion with dependent promotion, and intentional BLOCKED transitions.
Verification outcomes split into unconfigured/passed, quality-failed, and judge-unavailable: only the final
judge-unavailable outcome triggers bounded semantic recovery/HUMAN block (judge_fault is audit-only), quality failures
keep the worker retry pipeline, and stale verification discards cancelled/requeued tasks or reclaims a still-RUNNING
task's run and blocks it for HUMAN review. Mixin host must provide _store, _verifier, emit(), wake(), _handle_failure().
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.kanban.dispatcher_verification import (
    current_task_for_snapshot,
    run_verification_with_recovery,
    verification_evidence,
    verification_outcome,
    verification_record,
)
from myrm_agent_harness.toolkits.kanban.types import (
    BlockKind,
    KanbanTask,
    TaskEventKind,
    TaskRunOutcome,
    TaskStatus,
    VerificationOutcome,
    clear_completion_intent,
    has_completion_intent,
    take_run_usage,
)
from myrm_agent_harness.utils.logger_utils import get_agent_logger

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.kanban.protocols import CompletionVerifier, KanbanStore

logger = get_agent_logger(__name__)


class KanbanDispatcherOutcomeMixin:
    """Outcome handling of a finished task execution for KanbanDispatcher."""

    if TYPE_CHECKING:
        # Provided by KanbanDispatcher (the mixin host).
        _store: KanbanStore
        _verifier: CompletionVerifier | None

        def emit(self, event_type: str, task: KanbanTask) -> None: ...
        def wake(self) -> None: ...
        async def _handle_failure(
            self,
            task_id: str,
            error: str,
            run_id: str,
            *,
            result: str | None = None,
            metadata_patch: dict[str, object] | None = None,
        ) -> None: ...

    async def _handle_success(
        self,
        task_id: str,
        result: str,
        run_id: str,
    ) -> None:
        task = await self._store.get_task(task_id)
        if task is None:
            return
        if task.status != TaskStatus.RUNNING:
            if task.status == TaskStatus.BLOCKED:
                await self._store.complete_run(
                    run_id,
                    TaskRunOutcome.BLOCKED,
                    error=task.blocked_reason or result,
                )
                logger.info("Task %s blocked during execution", task_id[:8])
            else:
                logger.warning(
                    "Task %s status changed to %s during execution, discarding success result",
                    task_id[:8],
                    task.status.value,
                )
                await self._store.complete_run(
                    run_id,
                    TaskRunOutcome.RECLAIMED,
                    error="Status changed during execution",
                )
            return

        if has_completion_intent(task.metadata):
            result = task.result or result

        verification_meta: dict[str, object] | None = None
        if self._verifier:
            loop = await run_verification_with_recovery(self._store, self._verifier, task, result, run_id)
            if loop.stale:
                await self._handle_stale_verification(task_id, run_id)
                return
            fresh = await current_task_for_snapshot(self._store, task_id, run_id, loop.snapshot)
            if fresh is None:
                await self._handle_stale_verification(task_id, run_id)
                return
            task = fresh
            vr = loop.result
            outcome = verification_outcome(vr)
            record = verification_record(vr, attempts=loop.attempts, judge_fault=loop.judge_fault)
            if outcome in (VerificationOutcome.PASSED, VerificationOutcome.UNCONFIGURED):
                verification_meta = {"verification": record}
            else:
                reason = vr.reason or "Completion verification failed"
                logger.warning("Task %s failed verification: %s", task_id[:8], reason)
                await self._store.append_event(
                    task_id,
                    TaskEventKind.VERIFICATION_FAILED,
                    payload={
                        "reason": reason,
                        "error_logs": vr.error_logs or "",
                        "outcome": outcome.value,
                        "attempts": loop.attempts,
                        "judge_fault": loop.judge_fault,
                        "evidence": verification_evidence(vr),
                    },
                    run_id=run_id,
                )
                self.emit("verification_failed", task)
                if outcome == VerificationOutcome.JUDGE_UNAVAILABLE:
                    if await current_task_for_snapshot(self._store, task_id, run_id, loop.snapshot) is None:
                        await self._handle_stale_verification(task_id, run_id)
                        return
                    await self._blocked_by_unavailable_verification(task_id, result, run_id, reason, record)
                    return
                if await current_task_for_snapshot(self._store, task_id, run_id, loop.snapshot) is None:
                    await self._handle_stale_verification(task_id, run_id)
                    return
                await self._handle_failure(
                    task_id,
                    reason,
                    run_id,
                    metadata_patch={"verification": record},
                )
                return

        run_token_usage, run_cost_usd = take_run_usage(task.metadata)
        if verification_meta:
            task.metadata = {**task.metadata, **verification_meta}

        if task.require_approval:
            task.status = TaskStatus.IN_REVIEW
            task.result = result
            task.consecutive_failures = 0
            task.block_cycle_count = 0
            task.error = ""
            task.progress_note = None
            task.metadata = clear_completion_intent(dict(task.metadata))
            await self._store.save_task(task)
            await self._store.complete_run(
                run_id,
                TaskRunOutcome.COMPLETED,
                summary=result,
                token_usage=run_token_usage,
                cost_usd=run_cost_usd,
            )
            await self._store.append_event(
                task_id,
                TaskEventKind.REVIEW_REQUESTED,
                run_id=run_id,
            )
            self.emit("task_review_requested", task)
            self.wake()
            logger.info("Task %s submitted for review", task_id[:8])
            return

        task.status = TaskStatus.COMPLETED
        task.result = result
        task.completed_at = datetime.now(UTC)
        task.consecutive_failures = 0
        task.block_cycle_count = 0
        task.error = ""
        task.progress_note = None
        task.metadata = clear_completion_intent(dict(task.metadata))
        await self._store.save_task(task)
        await self._store.complete_run(
            run_id,
            TaskRunOutcome.COMPLETED,
            summary=result,
            token_usage=run_token_usage,
            cost_usd=run_cost_usd,
        )
        await self._store.append_event(
            task_id,
            TaskEventKind.COMPLETED,
            run_id=run_id,
        )
        self.emit("task_completed", task)
        await self._promote_dependents(task_id)
        self.wake()
        logger.info("Task %s completed", task_id[:8])

    async def _handle_stale_verification(self, task_id: str, run_id: str) -> None:
        """Discard writeback for a changed task; if it is still RUNNING with an active run, reclaim and block safely."""
        current = await self._store.get_task(task_id)
        runs = await self._store.list_runs(task_id)
        run_active = any(run.run_id == run_id and not run.is_finished for run in runs)
        if not run_active:
            logger.warning("Task %s changed during verification; discarding stale result", task_id[:8])
            return
        if current is None or current.status != TaskStatus.RUNNING:
            await self._store.complete_run(
                run_id,
                TaskRunOutcome.RECLAIMED,
                error="Task changed during verification",
            )
            logger.warning("Task %s changed during verification; reclaimed stale run", task_id[:8])
            return
        current.status = TaskStatus.BLOCKED
        current.block_kind = BlockKind.HUMAN
        current.blocked_reason = (
            "Task changed during verification; the stale verification result was not applied. "
            "Review the edited task and retry or archive it."
        )
        current.progress_note = None
        current.error = ""
        current.consecutive_failures = 0
        await self._store.save_task(current)
        await self._store.complete_run(
            run_id,
            TaskRunOutcome.RECLAIMED,
            error="Task changed during verification",
        )
        await self._store.append_event(
            task_id,
            TaskEventKind.BLOCKED,
            payload={
                "reason": current.blocked_reason,
                "block_kind": BlockKind.HUMAN.value,
                "stale_verification": True,
            },
            run_id=run_id,
        )
        self.emit("task_blocked", current)
        self.wake()
        logger.warning("Task %s changed during verification; moved to HUMAN review and reclaimed run", task_id[:8])

    async def _blocked_by_unavailable_verification(
        self,
        task_id: str,
        result: str,
        run_id: str,
        reason: str,
        record: dict[str, object],
    ) -> None:
        """Preserve the worker result and hand a judge-unavailable task to a human, never re-dispatching the worker."""
        await self._handle_blocked(
            task_id,
            f"Verification unavailable: {reason}. Worker result preserved for human review.",
            run_id,
            block_kind=BlockKind.HUMAN,
            metadata_patch={"verification": record},
            result=result,
        )

    async def _handle_blocked(
        self,
        task_id: str,
        reason: str,
        run_id: str,
        *,
        block_kind: BlockKind = BlockKind.HUMAN,
        scheduled_until: datetime | None = None,
        metadata_patch: dict[str, object] | None = None,
        result: str | None = None,
    ) -> None:
        """Handle an intentional task blockage (e.g., human review, wait state, budget limit pause).

        Persists the task status as BLOCKED, records a clean TaskRunOutcome.BLOCKED without
        incrementing consecutive_failures or triggering crash/retry degradation.
        """
        task = await self._store.get_task(task_id)
        if task is None:
            return

        task.status = TaskStatus.BLOCKED
        if result is not None:
            task.result = result
        task.blocked_reason = reason
        task.block_kind = block_kind
        task.scheduled_until = scheduled_until
        task.progress_note = None
        task.error = ""
        # Do not increment consecutive_failures for intentional blocks
        task.consecutive_failures = 0

        if metadata_patch:
            task.metadata = {**task.metadata, **metadata_patch}

        run_token_usage, run_cost_usd = take_run_usage(task.metadata)

        await self._store.save_task(task)
        await self._store.complete_run(
            run_id,
            TaskRunOutcome.BLOCKED,
            error=reason,
            token_usage=run_token_usage,
            cost_usd=run_cost_usd,
        )
        await self._store.append_event(
            task_id,
            TaskEventKind.BLOCKED,
            payload={
                "reason": reason,
                "block_kind": block_kind.value,
                **({"scheduled_until": scheduled_until.isoformat()} if scheduled_until else {}),
            },
            run_id=run_id,
        )
        self.emit("task_blocked", task)
        self.wake()
        logger.info("Task %s entered intentional BLOCKED (%s): %s", task_id[:8], block_kind.value, reason[:80])

    # -- Dependency promotion --

    async def _promote_dependents(self, completed_task_id: str) -> None:
        """Promote BACKLOG children to READY when all their parents are terminal."""
        children_ids = await self._store.list_children(completed_task_id)
        for child_id in children_ids:
            child = await self._store.get_task(child_id)
            if child is None or child.status != TaskStatus.BACKLOG:
                continue
            if await self._store.are_dependencies_met(child_id):
                child.status = TaskStatus.READY
                await self._store.save_task(child)
                await self._store.append_event(
                    child_id,
                    TaskEventKind.PROMOTED,
                    payload={"trigger_task_id": completed_task_id},
                )
                self.emit("task_promoted", child)
                logger.info(
                    "Task %s promoted to READY (parent %s completed)",
                    child_id[:8],
                    completed_task_id[:8],
                )
