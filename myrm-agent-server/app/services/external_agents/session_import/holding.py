"""Which chat or kanban task already holds a conversation of an external agent.

[INPUT]
- app.database.repositories.cli_session_owner_repo::CliSessionOwnerRepository (POS: the chats and tasks that hold CLI session ids)
- sqlalchemy.ext.asyncio::AsyncSession (POS: async database session)

[OUTPUT]
- imported_chat_id: the id of the chat a conversation is imported as
- Holding: who holds one conversation
- holdings: who holds each of some conversations

[POS]
A conversation has one home in Myrm. A chat holds it when it continues it (its stored record names the agent's session
id) or when it was imported from it and only keeps its history; a kanban task holds it when it continues it. Importing
the same conversation twice therefore finds the first chat again instead of making a second, and a conversation a task
continues is not offered to a chat, since two owners would each carry on a conversation the other cannot see.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.database.repositories.cli_session_owner_repo import CliSessionOwnerRepository

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True, slots=True)
class Holding:
    # The chat that holds the conversation; None when only a task does.
    chat_id: str | None
    # That chat is in the trash.
    trashed: bool
    # That chat continues the conversation, so the agent can carry on from it; False when it keeps only the history.
    continues: bool
    task_id: str | None


def imported_chat_id(agent_name: str, session_id: str) -> str:
    """The id of the chat the conversation ``session_id`` of ``agent_name`` is imported as: the same one every time."""
    digest = hashlib.sha256(f"{agent_name}\0{session_id}".encode()).hexdigest()
    return f"imp_{digest[:24]}"


async def holdings(db: AsyncSession, agent_name: str, session_ids: Sequence[str]) -> dict[str, Holding]:
    """Of ``session_ids``, the conversations a chat or a task holds, each with who."""
    held = await CliSessionOwnerRepository.holders(db, agent_name, session_ids)
    imported = {session_id: imported_chat_id(agent_name, session_id) for session_id in session_ids}
    trashed = await CliSessionOwnerRepository.trashed_by_id(db, list(imported.values()))
    found: dict[str, Holding] = {}
    for session_id in session_ids:
        task_id = held.tasks.get(session_id)
        if (chat := held.chats.get(session_id)) is not None:
            found[session_id] = Holding(chat.chat_id, chat.trashed, True, task_id)
        elif imported[session_id] in trashed:
            found[session_id] = Holding(imported[session_id], trashed[imported[session_id]], False, task_id)
        elif task_id is not None:
            found[session_id] = Holding(None, False, False, task_id)
    return found
