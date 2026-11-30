"""Chat external-agent permission rule repository.

[INPUT]
app.database.models::Chat (POS: 会话与消息域模型。管理聊天会话、消息记录和对话分支)
sqlalchemy.ext.asyncio::AsyncSession (POS: async database session)

[OUTPUT]
entries_of: a stored rules column as a list of entries
ChatPermissionRuleRepository: read and write the standing permission rules of a chat, as the entries they are stored as

[POS]
外部 Agent 权限规则仓储。读写 Chat.external_agent_permission_rules（规则条目的 JSON 列表；条目的含义与校验在
``app.services.external_agents.permission_rules``，这里只管存取）。写入口跳过不存在的会话与无痕会话（规则放行的是
之后的操作，无痕会话什么都不留），且不触碰 `updated_at`：规则是记账，不是会话活动。分支不继承父聊天的规则。
"""

from __future__ import annotations

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Chat


def entries_of(value: object) -> list[object]:
    """The stored column as a list; anything else (a JSON ``null``, a corrupt value) holds no rules."""
    return list(value) if isinstance(value, list) else []


class ChatPermissionRuleRepository:
    """Reads and writes the permission rule entries of a chat.

    ``put`` replaces the whole list: the caller holds the SQLite write lock for the transaction (``acquire_write_lock``)
    and has read the list under it, so two writers cannot overwrite each other's entry.
    """

    @staticmethod
    async def get(db: AsyncSession, chat_id: str) -> list[object]:
        """The entries stored for the chat; none when the chat does not exist."""
        stored = (await db.execute(select(Chat.external_agent_permission_rules).where(Chat.id == chat_id))).scalar_one_or_none()
        return entries_of(stored)

    @staticmethod
    async def put(db: AsyncSession, chat_id: str, entries: list[dict[str, object]]) -> bool:
        """Store ``entries``; returns ``False`` for a missing chat and for an incognito chat (which keeps nothing)."""
        incognito = (await db.execute(select(Chat.is_incognito).where(Chat.id == chat_id))).one_or_none()
        if incognito is None or incognito.is_incognito:
            return False
        await db.execute(
            update(Chat).where(Chat.id == chat_id).values(external_agent_permission_rules=entries, updated_at=Chat.updated_at)
        )
        return True
