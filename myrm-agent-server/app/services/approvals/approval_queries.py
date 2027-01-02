"""
[INPUT]
- app.database.models.approval::ApprovalRecord (POS: 审批持久化模型)
- app.services.skills.growth.constants::GROWTH_ACTION_TYPES (POS: growth draft 分流 SSOT，后台判定的 SQL 形式据此构造)

[OUTPUT]
- ApprovalQueries: 审批记录的只读查询基类，ApprovalRegistry 继承它（调用方仍经 ApprovalRegistry 访问）
- get_approval / list_pending / list_pending_growth: 按 ID 取记录、全局待办列表（排除后台 growth 草稿）、后台 growth 草稿（去重/上限 SSOT）
- count_pending_for_chat / list_pending_for_chat: 一个会话的待办计数与按类型的待办列表，共用同一条「待办」判定
- count_pending_task_approvals: 绑定到看板任务的外部 Agent 权限待办计数（手机端只读提示）

[POS]
「待办」判定的 SQL 形式只在这里定义一次（`_BACKGROUND_GROWTH`、`_pending_of_chat`）：全局列表、会话计数、会话列表与后台 growth 列表都从这里取，改规则只改这一处。
会话来源由子类的 `_open_session` 提供，读与写因此共用同一个会话来源。
"""

from abc import ABC, abstractmethod
from collections.abc import Collection
from contextlib import AbstractAsyncContextManager

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.approval import ApprovalRecord
from app.services.approvals.external_agent_permission import ACTION_TYPE as EXTERNAL_AGENT_PERMISSION
from app.services.skills.growth.constants import GROWTH_ACTION_TYPES


class ApprovalQueries(ABC):
    """Read paths over approval records; the inheriting registry supplies the session they run in."""

    @classmethod
    @abstractmethod
    def _open_session(cls) -> AbstractAsyncContextManager[AsyncSession]:
        """Session the reads run in. The registry returns its own ``get_session``, so its reads and writes share one source."""

    # SQL form of is_background_growth_approval (keep the two in step). Background growth drafts live in the /skills/drafts
    # inbox, so the pending count and the approvals list leave them out while list_pending_growth returns only them.
    _BACKGROUND_GROWTH = and_(
        ApprovalRecord.action_type.in_(GROWTH_ACTION_TYPES),
        or_(ApprovalRecord.thread_id.is_(None), ApprovalRecord.thread_id == ""),
    )

    @classmethod
    def _pending_of_chat(cls, chat_id: str) -> tuple[ColumnElement[bool], ...]:
        """What makes an approval one of ``chat_id``'s pending ones: the count and the per-chat list share it."""
        return (ApprovalRecord.status == "PENDING", ApprovalRecord.chat_id == chat_id, ~cls._BACKGROUND_GROWTH)

    @classmethod
    async def get_approval(cls, approval_id: str) -> ApprovalRecord | None:
        """Fetch an approval record by its ID."""
        async with cls._open_session() as db:
            stmt = select(ApprovalRecord).where(ApprovalRecord.id == approval_id)
            result = await db.execute(stmt)
            return result.scalar_one_or_none()

    @classmethod
    async def count_pending_for_chat(cls, chat_id: str, *, excluding: Collection[str] = ()) -> int:
        """How many approvals of ``chat_id`` wait for a person, those of the ``excluding`` types left out."""
        if not chat_id.strip():
            return 0
        async with cls._open_session() as db:
            stmt = select(func.count()).select_from(ApprovalRecord).where(*cls._pending_of_chat(chat_id))
            if excluding:
                stmt = stmt.where(ApprovalRecord.action_type.not_in(sorted(excluding)))
            result = await db.execute(stmt)
            return int(result.scalar_one())

    @classmethod
    async def list_pending_for_chat(cls, chat_id: str, action_types: Collection[str], limit: int = 50) -> list[ApprovalRecord]:
        """The pending approvals of ``chat_id`` whose type is in ``action_types``, oldest first (the one to expire first leads)."""
        if not chat_id.strip() or not action_types:
            return []
        async with cls._open_session() as db:
            stmt = (
                select(ApprovalRecord)
                .where(*cls._pending_of_chat(chat_id), ApprovalRecord.action_type.in_(sorted(action_types)))
                .order_by(ApprovalRecord.created_at.asc(), ApprovalRecord.id.asc())
                .limit(limit)
            )
            result = await db.execute(stmt)
            return list(result.scalars().all())

    @classmethod
    async def count_pending_task_approvals(cls) -> int:
        """How many task-bound external-agent permission approvals still wait (desktop-only mobile hint)."""
        async with cls._open_session() as db:
            stmt = (
                select(func.count())
                .select_from(ApprovalRecord)
                .where(
                    ApprovalRecord.status == "PENDING",
                    ApprovalRecord.action_type == EXTERNAL_AGENT_PERMISSION,
                    ApprovalRecord.task_id.is_not(None),
                )
            )
            return int((await db.execute(stmt)).scalar_one())

    @classmethod
    async def list_pending(cls, limit: int = 50, offset: int = 0) -> list[ApprovalRecord]:
        async with cls._open_session() as db:
            stmt = (
                select(ApprovalRecord)
                .where(ApprovalRecord.status == "PENDING")
                .where(~cls._BACKGROUND_GROWTH)
                .order_by(ApprovalRecord.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
            result = await db.execute(stmt)
            return list(result.scalars().all())

    @classmethod
    async def list_pending_growth(cls, limit: int = 50, offset: int = 0) -> list[ApprovalRecord]:
        """List PENDING background-growth drafts (hidden from the global approvals inbox).

        `list_pending` intentionally excludes background growth drafts (skill_draft /
        skill_patch / semantic_memory without a thread_id) because they live in the
        /skills/drafts inbox. `persist_skill_draft_record` uses this to enforce
        deduplication and the pending-proposal cap on those same drafts.
        """
        async with cls._open_session() as db:
            stmt = (
                select(ApprovalRecord)
                .where(ApprovalRecord.status == "PENDING")
                .where(cls._BACKGROUND_GROWTH)
                .order_by(ApprovalRecord.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
            result = await db.execute(stmt)
            return list(result.scalars().all())
