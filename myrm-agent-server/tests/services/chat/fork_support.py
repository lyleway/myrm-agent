"""Builders shared by the fork step tests: a parent chat, a fork that must succeed, and readers for what the fork produced."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import platform_utils
from app.database.models import Chat, Message
from app.services.chat.conversation_fork_manager import ConversationForkManager
from tests.services.chat.disposal_support import point_event_log_at_scratch

_START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def isolate_fork(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Fork without a checkpointer and write the fork's event into a scratch directory, which is returned."""
    monkeypatch.setattr(platform_utils, "get_checkpointer", lambda: None)
    return point_event_log_at_scratch(tmp_path, monkeypatch)


async def make_parent(
    db: AsyncSession, contents: list[str], *, title: str | None = "Research Chat", workspace_dir: str | None = None
) -> str:
    """A chat whose messages are written one second apart, so their order is the order of ``contents``."""
    chat_id = str(uuid4())
    db.add(Chat(id=chat_id, title=title, workspace_dir=workspace_dir))
    for position, content in enumerate(contents):
        db.add(
            Message(
                id=str(uuid4()),
                chat_id=chat_id,
                role="user",
                content=content,
                sent_at=_START,
                sent_timezone="UTC",
                created_at=_START + timedelta(seconds=position),
            )
        )
    await db.commit()
    return chat_id


async def fork(
    db: AsyncSession,
    parent_id: str,
    index: int,
    *,
    new_title: str | None = None,
    fork_mode: str = "full_clone",
    acceptance_scope: str | None = None,
) -> str:
    """Fork ``parent_id`` at ``index`` and return the id of the new chat."""
    result = await ConversationForkManager.fork_conversation(
        db=db,
        parent_chat_id=parent_id,
        message_index=index,
        new_title=new_title,
        fork_mode=fork_mode,
        acceptance_scope=acceptance_scope,
    )
    assert result.success, result.error
    assert result.new_chat_id is not None
    return result.new_chat_id


async def title_of(db: AsyncSession, chat_id: str) -> str | None:
    return (await db.execute(select(Chat.title).where(Chat.id == chat_id))).scalar_one()


async def messages_of(db: AsyncSession, chat_id: str) -> list[Message]:
    stmt = select(Message).where(Message.chat_id == chat_id).order_by(Message.created_at)
    return list((await db.execute(stmt)).scalars())
