"""Bring one conversation an external agent saved into a chat of Myrm.

[INPUT]
- myrm_agent_harness.api::SessionSourceError (POS: why a source could not answer)
- myrm_agent_harness.toolkits.acp.types::delegation_session_id (POS: the key an agent's session is stored under in one chat)
- app.database.models::Chat, Message (POS: the chat and message rows)
- app.database.repositories.chat_repo::ChatRepository (POS: restoring a chat from the trash)
- app.database.repositories.uow::UnitOfWork (POS: one transaction that holds the write lock from its start)
- app.services.chat.conversation_recall_index_service::ConversationRecallIndexService (POS: makes the chat's text searchable for recall)
- app.services.memory.imports.secret_scrubber::scrub_sensitive_data (POS: removes the credentials a transcript carries before anything is stored)
- app.services.workspace.workspace_path_policy::resolve_recorded_workspace (POS: the gate for the folder a transcript says it ran in)
- .agents::ImportableAgent
- .errors::SessionImportError, SessionImportFailure, from_source_error
- .holding::holdings, imported_chat_id
- .render::render_messages

[OUTPUT]
- ImportedSession: the chat a conversation lives in now, and whether the agent can carry on from it
- import_agent_session: read the conversation and store it as a chat, or find the chat that already holds it

[POS]
The chat is stored directly, in one transaction: nothing here asks a model, extracts a memory or saves a skill, so a
conversation is brought in without being learned from. It is an ordinary chat (shown in the sidebar, searchable)
because the agent can only carry on a conversation a chat keeps the record of. The record (the agent's session id and the
folder it ran in) is written when that folder still exists and may be a workspace: the next turn then runs in the same
folder and the agent resumes the conversation; otherwise the chat keeps the history only. What the conversation holds is
rendered and scrubbed by ``render``, and so is the title the agent gave it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from myrm_agent_harness.api import SessionSourceError
from myrm_agent_harness.toolkits.acp.types import delegation_session_id

from app.database.models import Chat, Message
from app.database.repositories.chat_repo import ChatRepository
from app.database.repositories.uow import UnitOfWork
from app.services.chat.conversation_recall_index_service import ConversationRecallIndexService
from app.services.memory.imports.secret_scrubber import scrub_sensitive_data
from app.services.workspace.workspace_path_policy import resolve_recorded_workspace

from .errors import SessionImportError, SessionImportFailure, from_source_error
from .holding import holdings, imported_chat_id
from .render import RenderedMessage, render_messages

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from .agents import ImportableAgent


@dataclass(frozen=True, slots=True)
class ImportedSession:
    chat_id: str
    # False when the conversation was in Myrm already: the chat that holds it is returned (brought back from the trash).
    created: bool
    # The agent can carry on the conversation from the chat; False when the chat keeps the history only.
    continues: bool


async def import_agent_session(agent: ImportableAgent, session_id: str, *, folder: str | None) -> ImportedSession:
    """Store the conversation ``session_id`` of ``agent`` as a chat, or return the chat that holds it already.

    Raises:
        SessionImportError: the conversation cannot be read, has nothing to show, or a kanban task continues it.
    """
    scope = agent.scope(folder)
    try:
        result = await agent.source.read_session(session_id, cwd=scope)
    except SessionSourceError as exc:
        raise from_source_error(exc) from exc
    now = datetime.now(UTC)
    messages = render_messages(result.turns, created_at=result.created_at, now=now)
    if not messages:
        raise SessionImportError(SessionImportFailure.EMPTY, f"Session '{session_id}' holds no prompt or answer to show")
    workspace = resolve_recorded_workspace(result.detected_workspace_hint or scope)

    async with UnitOfWork(write=True) as uow:
        db = uow.session
        assert db is not None
        if (known := await _known(db, agent, session_id)) is not None:
            return known
        chat = _new_chat(agent, session_id, result.title, messages, workspace, now)
        db.add(chat)
        db.add_all(_message_rows(chat.id, messages))
        await db.flush()
        await ConversationRecallIndexService.rebuild_chat(db, chat.id)
        return ImportedSession(chat.id, created=True, continues=workspace is not None)


async def _known(db: AsyncSession, agent: ImportableAgent, session_id: str) -> ImportedSession | None:
    """The chat that holds the conversation already, brought back from the trash if it was there."""
    holding = (await holdings(db, agent.name, [session_id])).get(session_id)
    if holding is None:
        return None
    if holding.chat_id is None:
        raise SessionImportError(
            SessionImportFailure.IN_USE_BY_TASK, f"A kanban task continues session '{session_id}'; importing it would split it"
        )
    if holding.trashed:
        await ChatRepository.restore_chat(db, holding.chat_id)
    return ImportedSession(holding.chat_id, created=False, continues=holding.continues)


def _new_chat(
    agent: ImportableAgent, session_id: str, title: str, messages: list[RenderedMessage], workspace: str | None, now: datetime
) -> Chat:
    chat_id = imported_chat_id(agent.name, session_id)
    first_prompt = next((message.content for message in messages if message.role == "user"), "")
    return Chat(
        id=chat_id,
        title=scrub_sensitive_data(title).strip() or first_prompt[:50].strip() or agent.name,
        first_message=first_prompt or None,
        last_message=messages[-1].content,
        action_mode="agent",
        source=f"imported_{agent.backend}"[:50],
        workspace_dir=workspace,
        is_incognito=False,
        external_cli_sessions=(
            {delegation_session_id(agent.name, chat_id): {"cli_session_id": session_id, "cwd": workspace}}
            if workspace is not None
            else None
        ),
        created_at=messages[0].sent_at,
        updated_at=now,
    )


def _message_rows(chat_id: str, messages: list[RenderedMessage]) -> list[Message]:
    return [
        Message(
            id=f"{chat_id}_{index:06d}",
            chat_id=chat_id,
            role=message.role,
            content=message.content,
            sent_at=message.sent_at,
            sent_timezone="UTC",
            created_at=message.sent_at,
        )
        for index, message in enumerate(messages)
    ]
