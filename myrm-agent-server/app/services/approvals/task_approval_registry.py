"""Task-bound approval entry points mixed into ``ApprovalRegistry``.

[INPUT]
- app.database.models.approval::ApprovalRecord (POS: approval persistence model)
- app.services.approvals.task_approval::task_approval_block_reason (POS: task/run/request binding liveness check)

[OUTPUT]
- TaskApprovalRegistryMixin: withdraw_pending_for_task, withdraw_pending_for_tasks, task_approval_active

[POS]
Separates task-scoped approval operations from the generic registry so registry.py stays within its size budget while
ApprovalRegistry exposes the same public class methods.
"""

from __future__ import annotations

from collections.abc import Collection
from contextlib import AbstractAsyncContextManager
from typing import TYPE_CHECKING

from sqlalchemy import ColumnElement
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.approval import ApprovalRecord
from app.services.approvals.task_approval import task_approval_block_reason


class TaskApprovalRegistryMixin:
    """Task-bound withdrawal and post-approval liveness checks; the host provides the session and withdrawal core."""

    if TYPE_CHECKING:

        @classmethod
        def _open_session(cls) -> AbstractAsyncContextManager[AsyncSession]: ...

        @classmethod
        async def _withdraw_pending(cls, condition: ColumnElement[bool], *, status: str, note: str) -> int: ...

    @classmethod
    async def withdraw_pending_for_task(cls, task_id: str, *, status: str = "CANCELLED", note: str) -> int:
        """Close pending approvals bound to one kanban task and wake the turns waiting on them."""
        normalized = task_id.strip()
        if not normalized:
            return 0
        return await cls._withdraw_pending(ApprovalRecord.task_id == normalized, status=status, note=note)

    @classmethod
    async def withdraw_pending_for_tasks(cls, task_ids: Collection[str], *, status: str = "CANCELLED", note: str) -> int:
        """Close pending approvals bound to any of ``task_ids``."""
        normalized = sorted({task_id.strip() for task_id in task_ids if task_id.strip()})
        if not normalized:
            return 0
        return await cls._withdraw_pending(ApprovalRecord.task_id.in_(normalized), status=status, note=note)

    @classmethod
    async def task_approval_active(cls, approval_id: str) -> bool:
        """Whether an approved task permission approval still belongs to its active task run and deadline."""
        async with cls._open_session() as db:
            record = await db.get(ApprovalRecord, approval_id)
            if record is None or record.status != "APPROVED" or not record.task_id:
                return False
            return await task_approval_block_reason(db, record) is None
