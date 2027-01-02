"""Close pending task approval cards when a kanban task ends, is deleted or changes executor.

[INPUT]
- app.services.approvals.registry::ApprovalRegistry (POS: unified approval registry; task-bound withdrawal wakes waiters)

[OUTPUT]
- withdraw_task_approvals: best-effort withdrawal helper used by task lifecycle paths

[POS]
Wiring between kanban lifecycle operations (archive/delete/reassign/reclaim/retry/review) and the approval registry.
A task's pending external-agent permission approval must be withdrawn when its run is no longer current so the waiting
turn is woken immediately and no stale card can later be approved against another run.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


async def withdraw_task_approvals(task_id: str, *, note: str) -> int:
    """Withdraw every pending approval bound to ``task_id``; a store failure is logged, never breaks the transition."""
    from app.services.approvals.registry import ApprovalRegistry

    try:
        return await ApprovalRegistry.withdraw_pending_for_task(task_id, status="CANCELLED", note=note)
    except Exception:
        logger.warning("Failed to withdraw pending approvals of task %s", task_id[:8], exc_info=True)
        return 0
