"""Who continues a conversation of an external agent: the chats and kanban tasks that hold its CLI session id.

[INPUT]
app.database.models::Chat (POS: 会话与消息域模型。管理聊天会话、消息记录和对话分支)
app.database.models.kanban::KanbanTaskModel (POS: kanban task row)
app.database.repositories.chat_cli_session_repo::sessions_of (POS: the column reader the chat and task repositories share)
myrm_agent_harness.toolkits.acp.types::delegation_session_id (POS: the key an agent's session is stored under in one chat or task)
sqlalchemy.ext.asyncio::AsyncSession (POS: async database session)

[OUTPUT]
ChatHolder: a chat that continues a conversation, and whether it is in the trash.
SessionHolders: for a set of CLI session ids, the chat and the kanban task that hold each.
CliSessionOwnerRepository: find the holders of CLI session ids, and which chats exist.

[POS]
外部 CLI Agent 会话归属仓储（只读）。续接记录存在持有者自己的行里（Chat / KanbanTaskModel 的 external_cli_sessions，
键是 harness 的 `delegation_session_id(agent, 持有者 id)`），所以「谁在续接这段对话」只能从持有者一侧反查：
只看该 Agent 在各持有者名下的那一个键，不扫描别的 Agent 的记录。
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass

from myrm_agent_harness.toolkits.acp.types import delegation_session_id
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Chat
from app.database.models.kanban import KanbanTaskModel
from app.database.repositories.chat_cli_session_repo import sessions_of


@dataclass(frozen=True, slots=True)
class ChatHolder:
    chat_id: str
    trashed: bool


@dataclass(frozen=True, slots=True)
class SessionHolders:
    # CLI session id -> the chat that continues it (a chat that is not in the trash is preferred over one that is).
    chats: Mapping[str, ChatHolder]
    # CLI session id -> the kanban task that continues it.
    tasks: Mapping[str, str]


def _held_by(stored: object, agent_name: str, holder_id: str) -> str | None:
    """The CLI session id ``agent_name`` continues for ``holder_id``, from the holder's stored column."""
    entry = sessions_of(stored).get(delegation_session_id(agent_name, holder_id))
    cli_session_id = entry.get("cli_session_id") if isinstance(entry, dict) else None
    return cli_session_id if isinstance(cli_session_id, str) else None


class CliSessionOwnerRepository:
    @staticmethod
    async def holders(db: AsyncSession, agent_name: str, session_ids: Collection[str]) -> SessionHolders:
        """The chats and tasks that continue any of ``session_ids`` with the agent ``agent_name``."""
        wanted = set(session_ids)
        chats: dict[str, ChatHolder] = {}
        chat_rows = await db.execute(
            select(Chat.id, Chat.deleted_at, Chat.external_cli_sessions)
            .where(Chat.external_cli_sessions.is_not(None))
            .order_by(Chat.deleted_at.is_(None).desc(), Chat.updated_at.desc())
        )
        for chat_id, deleted_at, stored in chat_rows:
            if (held := _held_by(stored, agent_name, chat_id)) in wanted:
                chats.setdefault(held, ChatHolder(chat_id, deleted_at is not None))

        tasks: dict[str, str] = {}
        task_rows = await db.execute(
            select(KanbanTaskModel.id, KanbanTaskModel.external_cli_sessions)
            .where(KanbanTaskModel.external_cli_sessions.is_not(None))
            .order_by(KanbanTaskModel.updated_at.desc())
        )
        for task_id, stored in task_rows:
            if (held := _held_by(stored, agent_name, task_id)) in wanted:
                tasks.setdefault(held, task_id)
        return SessionHolders(chats, tasks)

    @staticmethod
    async def trashed_by_id(db: AsyncSession, chat_ids: Collection[str]) -> dict[str, bool]:
        """Of ``chat_ids``, those that exist, each with whether it is in the trash."""
        if not chat_ids:
            return {}
        rows = await db.execute(select(Chat.id, Chat.deleted_at).where(Chat.id.in_(chat_ids)))
        return {chat_id: deleted_at is not None for chat_id, deleted_at in rows}
