"""Messages that carry a plan the way a saved turn carries it, for tests of the plan a conversation branch holds.

[INPUT]
- myrm_agent_harness.agent.meta_tools.progress.events::emit_plan_update (POS: the producer of the plan snapshot; its output is not rebuilt by hand)
- myrm_agent_harness.agent.meta_tools.progress.todo_write_tool::create_todo_write_tool (POS: the real todo_write a turn calls)
- app.services.agent.streaming_support.stream_collector::StreamContentCollector (POS: builds the extra_data a message is saved with)
- app.database.dto::MessageDTO (POS: the message a branch is folded from)
- tests.support.policy_sqlite::PolicyDb (POS: a file database running the production transaction policy)

[OUTPUT]
- saved_extra_data: the extra_data the collector saves for a turn whose last todo_write wrote a plan
- turn_todo_write: the list the real todo_write of a turn wrote for a chat, read back from its file
- READING_PLAN, REVIEWED_PLAN, FINISHED_PLAN: the todo_write payloads of a list in progress, a later review and a finished list
- message_row: a message of a chat at a given time
- assistant_message: an assistant message of a chat, created now
- seed_chat: a chat with its messages in a policy database, bound to a working folder when one is given
- store_chat: a chat with its messages in the app's database, for API tests
- store_messages: messages appended to a chat that already exists in the app's database
- shown_and_read: the plan a chat shows next to the list its agent reads from the folder the chat works in

[POS]
A test that writes the slot key into a message by hand keeps passing when the collector stops writing it. The extra_data
here is what the real collector saves for the event the real producer emits, and the list is what the real todo_write
writes, so a test of a fork or a plan file starts from the files a turn leaves behind.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from myrm_agent_harness.agent.meta_tools.progress.events import emit_plan_update
from myrm_agent_harness.agent.meta_tools.progress.schemas import TodoStore
from myrm_agent_harness.agent.meta_tools.progress.storage import read_todos_sync_from_workspace
from myrm_agent_harness.agent.meta_tools.progress.todo_write_tool import create_todo_write_tool
from myrm_agent_harness.core.context_vars import chat_id_var
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.dto import MessageDTO
from app.database.models import Chat, Message
from app.database.repositories.chat_repo import ChatRepository
from app.platform_utils import get_session_factory
from app.services.agent.streaming_support.stream_collector import StreamContentCollector
from app.services.chat.chat_todo_sync import resolve_session_todo_store
from app.services.chat.effective_workspace import find_chat_workspace_root
from tests.support.policy_sqlite import PolicyDb

_EMIT = "myrm_agent_harness.agent.meta_tools.progress.events.emit_custom_event_sync"

READING_PLAN = [
    {"id": "1", "content": "Read the module", "status": "in_progress"},
    {"id": "2", "content": "Write the change", "status": "pending"},
]
REVIEWED_PLAN = [
    {"id": "1", "content": "Read the module", "status": "completed"},
    {"id": "2", "content": "Write the change", "status": "in_progress"},
]
FINISHED_PLAN = [
    {"id": "1", "content": "Read the module", "status": "completed"},
    {"id": "2", "content": "Write the change", "status": "completed"},
]


def saved_extra_data(store: TodoStore) -> dict[str, object]:
    """The extra_data the collector saves for a turn whose last ``todo_write`` wrote ``store``."""
    sent: list[tuple[str, object]] = []
    with patch(_EMIT, lambda name, data: sent.append((name, data))):
        emit_plan_update(store)
    collector = StreamContentCollector()
    for name, snapshot in sent:
        collector.feed_event({"type": name, "data": snapshot})
    extra_data = collector.extra_data
    assert extra_data is not None, "the collector saved nothing for a turn that wrote a plan"
    return extra_data


def message_row(
    chat_id: str,
    message_id: str,
    role: str,
    created_at: datetime,
    *,
    content: str = "",
    extra_data: dict[str, object] | None = None,
    sibling_group_id: str | None = None,
    is_active: bool = True,
) -> MessageDTO:
    return MessageDTO(
        id=message_id,
        chat_id=chat_id,
        role=role,
        content=content,
        sent_at=created_at,
        sent_timezone="UTC",
        created_at=created_at,
        extra_data=extra_data,
        sibling_group_id=sibling_group_id,
        is_active=is_active,
    )


def assistant_message(
    chat_id: str,
    *,
    extra_data: dict[str, object] | None = None,
    message_id: str | None = None,
    content: str = "",
) -> MessageDTO:
    now = datetime.now(UTC)
    return message_row(chat_id, message_id or f"msg-{now.timestamp()}", "assistant", now, content=content, extra_data=extra_data)


async def seed_chat(db: PolicyDb, chat_id: str, messages: list[MessageDTO], *, workspace: Path | None = None) -> None:
    async with db.factory() as session:
        session.add(Chat(id=chat_id, title="Test", source="web", workspace_dir=str(workspace) if workspace is not None else None))
        await session.flush()
        await ChatRepository.add_messages(session, messages)
        await session.commit()


def turn_todo_write(workspace: Path, chat_id: str, todos: list[dict[str, object]], *, merge: bool = False) -> TodoStore:
    """The list the real ``todo_write`` of a turn in ``chat_id`` wrote under ``workspace``, read back from its file."""
    token = chat_id_var.set(chat_id)
    try:
        reply = json.loads(create_todo_write_tool(str(workspace)).invoke({"todos": todos, "merge": merge}))
    finally:
        chat_id_var.reset(token)
    assert "error" not in reply, f"todo_write refused the list: {reply}"
    store = read_todos_sync_from_workspace(str(workspace), chat_id)
    assert store is not None, "todo_write wrote no list file"
    return store


_STARTED = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)


def _add_messages(
    db: AsyncSession, chat_id: str, rows: Sequence[tuple[str, str, dict[str, object] | None]], started: datetime
) -> None:
    """Add ``(role, content, extra_data)`` rows to ``chat_id``, one second apart in order from ``started``.

    The timestamps are explicit so the fork point is the row the test names, not whichever row a shared timestamp sorts first.
    """
    for index, (role, content, extra_data) in enumerate(rows):
        sent_at = started + timedelta(seconds=index)
        db.add(
            Message(
                id=str(uuid.uuid4()),
                chat_id=chat_id,
                role=role,
                content=content,
                extra_data=extra_data,
                sent_at=sent_at,
                sent_timezone="UTC",
                created_at=sent_at,
            )
        )


async def store_chat(
    chat_id: str,
    workspace: Path | None,
    rows: Sequence[tuple[str, str, dict[str, object] | None]],
    *,
    roots: Sequence[Path] = (),
) -> None:
    """A chat in the app's database whose messages are ``(role, content, extra_data)`` rows, one second apart in order.

    ``roots`` are the chat's extra writable folders, the access roots a chat keeps besides its working folder.
    """
    async with get_session_factory()() as db:
        db.add(
            Chat(
                id=chat_id,
                title="Test",
                source="web",
                workspace_dir=str(workspace) if workspace is not None else None,
                session_access_roots=[
                    {"path": str(root), "writable": True, "label": "", "source": "persisted"} for root in roots
                ],
                created_at=_STARTED,
                updated_at=_STARTED,
            )
        )
        _add_messages(db, chat_id, rows, _STARTED)
        await db.commit()


async def store_messages(chat_id: str, rows: Sequence[tuple[str, str, dict[str, object] | None]]) -> None:
    """Append ``(role, content, extra_data)`` rows after the last message of a chat in the app's database."""
    async with get_session_factory()() as db:
        last = await db.scalar(select(func.max(Message.created_at)).where(Message.chat_id == chat_id))
        _add_messages(db, chat_id, rows, (last or _STARTED) + timedelta(seconds=1))
        await db.commit()


async def shown_and_read(chat_id: str) -> tuple[TodoStore | None, TodoStore | None]:
    """The plan ``chat_id`` shows, and the list its agent reads from the folder the chat works in."""
    root = await find_chat_workspace_root(chat_id)
    read = read_todos_sync_from_workspace(str(root), chat_id) if root is not None else None
    return await resolve_session_todo_store(chat_id), read
