"""Chat worktree repository.

[INPUT]
app.database.models::Chat, ChatWorktree (POS: 会话与隔离副本登记)
app.database.dto::ChatWorktreeDTO (POS: 隔离副本的传输对象)
sqlalchemy.ext.asyncio::AsyncSession (POS: async database session)

[OUTPUT]
ChatWorktreeRepository: read and write the isolated working copies a chat holds.

[POS]
会话隔离副本登记仓储。一行一个（会话，仓库）；读后写由调用方持 SQLite 写锁。登记行不挂外键：永久删除会话的清理在会话行
删掉之后才运行，仍要靠这些行知道该清哪个目录与分支。
"""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.dto import ChatWorktreeDTO
from app.database.models import Chat, ChatWorktree


class ChatWorktreeRepository:
    @staticmethod
    async def list_for_chat(db: AsyncSession, chat_id: str) -> list[ChatWorktreeDTO]:
        """The copies of ``chat_id``, oldest first."""
        rows = await db.execute(
            select(ChatWorktree).where(ChatWorktree.chat_id == chat_id).order_by(ChatWorktree.created_at, ChatWorktree.id)
        )
        return [ChatWorktreeDTO.model_validate(row) for row in rows.scalars()]

    @staticmethod
    async def get(db: AsyncSession, chat_id: str, worktree_id: str) -> ChatWorktreeDTO | None:
        """One copy, only when it belongs to ``chat_id``."""
        row = (
            await db.execute(select(ChatWorktree).where(ChatWorktree.id == worktree_id, ChatWorktree.chat_id == chat_id))
        ).scalar_one_or_none()
        return ChatWorktreeDTO.model_validate(row) if row else None

    @staticmethod
    async def add(db: AsyncSession, worktree: ChatWorktreeDTO) -> None:
        db.add(ChatWorktree(**worktree.model_dump(exclude={"created_at"})))
        await db.flush()

    @staticmethod
    async def delete(db: AsyncSession, worktree_id: str) -> None:
        await db.execute(delete(ChatWorktree).where(ChatWorktree.id == worktree_id))

    @staticmethod
    async def orphaned_chat_ids(db: AsyncSession) -> list[str]:
        """Chats that hold copies although the chat itself is gone."""
        rows = await db.execute(select(ChatWorktree.chat_id).where(ChatWorktree.chat_id.not_in(select(Chat.id))).distinct())
        return list(rows.scalars())

    @staticmethod
    async def source_roots(db: AsyncSession) -> list[str]:
        """The repositories every copy, of any chat, was cut from.

        A copy commits to its branch in its repository and is torn down through it, so a sandbox that shares files with the
        repository is held until the copy's row is gone, whoever still works in the sandbox.
        """
        rows = await db.execute(select(ChatWorktree.source_root))
        return list(rows.scalars())
