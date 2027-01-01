"""Chat external CLI session repository.

[INPUT]
app.database.models::Chat (POS: 会话与消息域模型。管理聊天会话、消息记录和对话分支)
app.database.repositories.fork_lineage_repo::ForkLineageRepository (POS: 分支谱系：沿父链向上的祖先聊天)
myrm_agent_harness.toolkits.acp.types::delegation_session_id (POS: the key an agent's session is stored under in one chat)
sqlalchemy.ext.asyncio::AsyncSession (POS: async database session)

[OUTPUT]
CliSessionEntry: one stored external CLI session, ``{"cli_session_id": ..., "cwd": ...}``, plus ``"account"`` when it names one.
sessions_of: a stored sessions column as a mapping (shared with the task repository, whose column has the same shape).
ChatCliSessionRepository: read and write the external CLI session entries of a chat, and ask whether its lineage holds one.

[POS]
外部 CLI Agent 会话记录仓储。读写 Chat.external_cli_sessions（harness session id → CLI 原生会话 id 与创建它的目录），
写入口跳过不存在的会话与无痕会话，且不触碰 `updated_at`：续接记录是记账，不是会话活动。
分支不继承父聊天的会话记录，`lineage_holds` 沿分支谱系往上看该 Agent 是否已经参与过这段对话。
"""

from __future__ import annotations

from typing import TypeAlias

from myrm_agent_harness.toolkits.acp.types import delegation_session_id
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Chat
from app.database.repositories.fork_lineage_repo import ForkLineageRepository

CliSessionEntry: TypeAlias = dict[str, str]


def sessions_of(value: object) -> dict[str, object]:
    """The stored column as a mapping; anything else (a JSON ``null``, a corrupt value) holds no sessions."""
    return dict(value) if isinstance(value, dict) else {}


class ChatCliSessionRepository:
    """Reads and writes the CLI-native session ids an external agent resumes a chat's conversation with.

    ``put`` reads before it writes: the caller holds the SQLite write lock for the transaction
    (``acquire_write_lock``) so two writers cannot overwrite each other's entry.
    """

    @staticmethod
    async def get(db: AsyncSession, chat_id: str, session_id: str) -> CliSessionEntry | None:
        """Return the stored entry of ``session_id``, or ``None`` when the chat or the entry does not exist."""
        stored = (await db.execute(select(Chat.external_cli_sessions).where(Chat.id == chat_id))).scalar_one_or_none()
        entry = sessions_of(stored).get(session_id)
        return entry if isinstance(entry, dict) else None

    @staticmethod
    async def lineage_holds(db: AsyncSession, chat_id: str, agent_name: str) -> bool:
        """Whether the chat, or a chat it was forked from (at any depth), holds a session of ``agent_name``.

        A fork starts with none of its parents' sessions, so a fork reads its ancestors to learn that the agent has
        already been part of this conversation.
        """
        for owner in (chat_id, *await ForkLineageRepository.ancestors(db, chat_id)):
            if await ChatCliSessionRepository.get(db, owner, delegation_session_id(agent_name, owner)) is not None:
                return True
        return False

    @staticmethod
    async def put(db: AsyncSession, chat_id: str, session_id: str, entry: CliSessionEntry) -> None:
        """Store ``entry``; a missing chat and an incognito chat (which keeps nothing) are left untouched."""
        row = (await db.execute(select(Chat.is_incognito, Chat.external_cli_sessions).where(Chat.id == chat_id))).one_or_none()
        if row is None or row.is_incognito:
            return
        sessions = {**sessions_of(row.external_cli_sessions), session_id: entry}
        await db.execute(
            update(Chat).where(Chat.id == chat_id).values(external_cli_sessions=sessions, updated_at=Chat.updated_at)
        )
