"""Fork lineage repository: the chats a forked chat descends from.

[INPUT]
app.database.models::ConversationFork (POS: 对话分支表，child_chat_id 为主键：每个子会话唯一对应一个父会话)
sqlalchemy.ext.asyncio::AsyncSession (POS: async database session)

[OUTPUT]
ForkLineageRepository: walk from a chat up through the chats it was forked from.

[POS]
对话分支谱系仓储（只读）。分支（`/fork`、上下文分支）各记一条 `ConversationFork`，所以谱系只能从子往父一跳一跳查；
谱系自己绕回来的数据（理论上不会出现）以已访问集合截断，不会死循环。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import ConversationFork


class ForkLineageRepository:
    @staticmethod
    async def parent_of(db: AsyncSession, chat_id: str) -> str | None:
        """The chat ``chat_id`` was forked from, or ``None`` for a chat that is not a fork."""
        stmt = select(ConversationFork.parent_chat_id).where(ConversationFork.child_chat_id == chat_id)
        return (await db.execute(stmt)).scalar_one_or_none()

    @staticmethod
    async def ancestors(db: AsyncSession, chat_id: str) -> list[str]:
        """The chats ``chat_id`` descends from, nearest first: its parent, then the parent's parent, and so on."""
        lineage: list[str] = []
        seen = {chat_id}
        parent = await ForkLineageRepository.parent_of(db, chat_id)
        while parent is not None and parent not in seen:
            lineage.append(parent)
            seen.add(parent)
            parent = await ForkLineageRepository.parent_of(db, parent)
        return lineage
