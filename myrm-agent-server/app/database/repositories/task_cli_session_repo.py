"""Kanban task external CLI session repository.

[INPUT]
app.database.models.kanban::KanbanTaskModel (POS: kanban task row)
app.database.repositories.chat_cli_session_repo::CliSessionEntry, sessions_of (POS: the entry shape and the column reader the chat repository defines)
sqlalchemy.ext.asyncio::AsyncSession (POS: async database session)

[OUTPUT]
TaskCliSessionRepository: read and write the external CLI session entries of a kanban task.

[POS]
外部 CLI Agent 会话记录仓储（看板任务）。读写 KanbanTaskModel.external_cli_sessions（harness session id → CLI 原生会话 id
与创建它的目录），使任务在阻塞或失败后再次运行时续接外部 Agent 的同一段对话。写入口跳过不存在的任务，且不触碰
`updated_at`：续接记录是记账，不是任务活动。
"""

from __future__ import annotations

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.kanban import KanbanTaskModel
from app.database.repositories.chat_cli_session_repo import CliSessionEntry, sessions_of


class TaskCliSessionRepository:
    """Reads and writes the CLI-native session ids an external agent resumes a kanban task's conversation with.

    ``put`` reads before it writes: the caller holds the SQLite write lock for the transaction
    (``acquire_write_lock``) so two writers cannot overwrite each other's entry.
    """

    @staticmethod
    async def get(db: AsyncSession, task_id: str, session_id: str) -> CliSessionEntry | None:
        """Return the stored entry of ``session_id``, or ``None`` when the task or the entry does not exist."""
        stored = (
            await db.execute(select(KanbanTaskModel.external_cli_sessions).where(KanbanTaskModel.id == task_id))
        ).scalar_one_or_none()
        entry = sessions_of(stored).get(session_id)
        return entry if isinstance(entry, dict) else None

    @staticmethod
    async def put(db: AsyncSession, task_id: str, session_id: str, entry: CliSessionEntry) -> None:
        """Store ``entry``; a task that does not exist (it was deleted while its run was going) is left untouched."""
        row = (await db.execute(select(KanbanTaskModel.external_cli_sessions).where(KanbanTaskModel.id == task_id))).one_or_none()
        if row is None:
            return
        sessions = {**sessions_of(row.external_cli_sessions), session_id: entry}
        await db.execute(
            update(KanbanTaskModel)
            .where(KanbanTaskModel.id == task_id)
            .values(external_cli_sessions=sessions, updated_at=KanbanTaskModel.updated_at)
        )
