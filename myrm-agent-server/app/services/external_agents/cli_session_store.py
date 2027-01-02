"""Row-backed stores of external CLI session ids: one per chat, one per kanban task.

[INPUT]
- myrm_agent_harness.toolkits.acp.types::CliSessionRecord (POS: ACP runtime type definitions layer.)
- app.database.repositories.chat_cli_session_repo::ChatCliSessionRepository, CliSessionEntry (POS: 外部 CLI Agent 会话记录仓储)
- app.database.repositories.task_cli_session_repo::TaskCliSessionRepository (POS: 看板任务的外部 CLI Agent 会话记录仓储)
- app.database.factory::acquire_write_lock (POS: SQLite write lock for a transaction that reads before it writes)
- app.platform_utils::get_session_factory (POS: database sessions)

[OUTPUT]
- ChatCliSessionStore: harness ``CliSessionStore`` persisting one chat's external CLI sessions on the chat row
- TaskCliSessionStore: the same for one kanban task, on the task row
- chat_lineage_holds_session: whether a chat, or a chat it was forked from, already holds a session of an agent

[POS]
Server half of external-agent session continuity. The harness decides when to remember and persist a
CLI session id; these stores only give those ids a durable home, so a restart of the server resumes the same
external conversation. A record is never deleted, the next session the CLI announces overwrites it. Failures
propagate: the harness logs them and the turn carries on. A fork starts without its parents' records, so whether an agent
has been part of a chat's conversation is asked of the chat's lineage.
"""

from __future__ import annotations

from typing import Protocol

from myrm_agent_harness.toolkits.acp.types import CliSessionRecord
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.factory import acquire_write_lock
from app.database.repositories.chat_cli_session_repo import ChatCliSessionRepository, CliSessionEntry
from app.database.repositories.task_cli_session_repo import TaskCliSessionRepository
from app.platform_utils import get_session_factory


class _SessionRepository(Protocol):
    """What a row owner's repository offers (positional only: each names its owner column its own way)."""

    @staticmethod
    async def get(db: AsyncSession, owner_id: str, session_id: str, /) -> CliSessionEntry | None: ...

    @staticmethod
    async def put(db: AsyncSession, owner_id: str, session_id: str, entry: CliSessionEntry, /) -> None: ...


class _RowCliSessionStore:
    """The external CLI sessions of one row owner, kept on its row through ``_repository``."""

    _repository: type[_SessionRepository]

    def __init__(self, owner_id: str) -> None:
        self._owner_id = owner_id

    async def load(self, session_id: str) -> CliSessionRecord | None:
        async with get_session_factory()() as db:
            entry = await self._repository.get(db, self._owner_id, session_id)
        if not entry:
            return None
        cli_session_id, cwd, account = entry.get("cli_session_id"), entry.get("cwd"), entry.get("account")
        if not isinstance(cli_session_id, str) or not cli_session_id or not isinstance(cwd, str):
            return None
        # An entry without an account names none; one that names an account must name a real one.
        if account is not None and (not isinstance(account, str) or not account):
            return None
        return CliSessionRecord(cli_session_id, cwd, account)

    async def save(self, session_id: str, record: CliSessionRecord) -> None:
        entry = {"cli_session_id": record.cli_session_id, "cwd": record.cwd}
        if record.account is not None:
            entry["account"] = record.account
        async with get_session_factory()() as db:
            await acquire_write_lock(db)
            await self._repository.put(db, self._owner_id, session_id, entry)
            await db.commit()


class ChatCliSessionStore(_RowCliSessionStore):
    """The external CLI sessions of one chat, kept on the chat row."""

    _repository = ChatCliSessionRepository


class TaskCliSessionStore(_RowCliSessionStore):
    """The external CLI sessions of one kanban task, kept on the task row."""

    _repository = TaskCliSessionRepository


async def chat_lineage_holds_session(chat_id: str, agent_name: str) -> bool:
    """Whether ``chat_id``, or a chat it was forked from at any depth, already holds a session of ``agent_name``."""
    async with get_session_factory()() as db:
        return await ChatCliSessionRepository.lineage_holds(db, chat_id, agent_name)
