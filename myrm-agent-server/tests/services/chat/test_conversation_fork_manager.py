"""Unit tests for ConversationForkManager: creating a fork (the boundary, any message, the skills a session loaded, the
title and the missing parent). What a fork inherits, the fork information, the checkpoints and the lineage are in the
neighbouring ``test_conversation_fork_*.py`` modules."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.database.models import Chat, Message
from app.services.chat.conversation_fork_manager import (
    ConversationForkManager,
)


@pytest.mark.asyncio
async def test_fork_conversation_boundary_check(db_session, test_user):
    """Test message_index boundary validation (P1-5)."""
    # Create test chat with 5 messages
    chat_id = str(uuid4())
    chat = Chat(
        id=chat_id,
        title="Test Chat",
    )
    db_session.add(chat)

    now = datetime.now(timezone.utc)
    for i in range(5):
        msg = Message(
            id=str(uuid4()),
            chat_id=chat_id,
            role="user",
            content=f"Message {i}",
            sent_at=now,
            sent_timezone="UTC",
        )
        db_session.add(msg)

    await db_session.commit()

    # Test: message_index < 0 (invalid)
    result = await ConversationForkManager.fork_conversation(
        db=db_session,
        parent_chat_id=chat_id,
        message_index=-1,
    )

    assert not result.success
    assert "Invalid message_index" in result.error

    # Test: message_index >= total_messages (invalid)
    result = await ConversationForkManager.fork_conversation(
        db=db_session,
        parent_chat_id=chat_id,
        message_index=10,
    )

    assert not result.success
    assert "Invalid message_index" in result.error


@pytest.mark.asyncio
async def test_fork_conversation_from_any_message(db_session, test_user, monkeypatch):
    """Test that fork works from any valid message index."""
    monkeypatch.setattr(
        "app.services.chat.conversation_fork_manager.get_checkpointer",
        lambda: None,
        raising=False,
    )
    try:
        from app import platform_utils

        monkeypatch.setattr(platform_utils, "get_checkpointer", lambda: None)
    except Exception:
        pass

    chat_id = str(uuid4())
    chat = Chat(
        id=chat_id,
        title="Test Chat",
    )
    db_session.add(chat)

    now = datetime.now(timezone.utc)
    for i in range(5):
        msg = Message(
            id=str(uuid4()),
            chat_id=chat_id,
            role="user",
            content=f"Message {i}",
            sent_at=now,
            sent_timezone="UTC",
        )
        db_session.add(msg)

    await db_session.commit()

    result = await ConversationForkManager.fork_conversation(
        db=db_session,
        parent_chat_id=chat_id,
        message_index=2,
    )

    assert result.success
    assert result.new_chat_id is not None
    assert result.fork_point == 2


@pytest.mark.asyncio
async def test_fork_conversation_copies_session_loaded_skill_names(
    db_session,
    test_user,
    monkeypatch,
) -> None:
    """Forked chat inherits parent session_loaded_skill_names SSOT."""
    monkeypatch.setattr(
        "app.services.chat.conversation_fork_manager.get_checkpointer",
        lambda: None,
        raising=False,
    )
    try:
        from app import platform_utils

        monkeypatch.setattr(platform_utils, "get_checkpointer", lambda: None)
    except Exception:
        pass

    chat_id = str(uuid4())
    parent = Chat(
        id=chat_id,
        title="Parent",
        session_loaded_skill_names=["rail_skill", "pdf_skill"],
    )
    db_session.add(parent)

    now = datetime.now(timezone.utc)
    for i in range(3):
        db_session.add(
            Message(
                id=str(uuid4()),
                chat_id=chat_id,
                role="user",
                content=f"Message {i}",
                sent_at=now,
                sent_timezone="UTC",
            )
        )

    await db_session.commit()

    result = await ConversationForkManager.fork_conversation(
        db=db_session,
        parent_chat_id=chat_id,
        message_index=1,
    )

    assert result.success
    assert result.new_chat_id is not None

    child_stmt = select(Chat).where(Chat.id == result.new_chat_id)
    child_result = await db_session.execute(child_stmt)
    child_chat = child_result.scalar_one()

    assert child_chat.session_loaded_skill_names == ["rail_skill", "pdf_skill"]


@pytest.mark.asyncio
async def test_fork_with_custom_title(db_session, test_user, monkeypatch) -> None:
    """Fork with explicit new_title uses the provided title."""
    monkeypatch.setattr(
        "app.services.chat.conversation_fork_manager.get_checkpointer",
        lambda: None,
        raising=False,
    )
    try:
        from app import platform_utils

        monkeypatch.setattr(platform_utils, "get_checkpointer", lambda: None)
    except Exception:
        pass

    chat_id = str(uuid4())
    parent = Chat(id=chat_id, title="Parent")
    db_session.add(parent)

    now = datetime.now(timezone.utc)
    db_session.add(
        Message(
            id=str(uuid4()),
            chat_id=chat_id,
            role="user",
            content="Hello",
            sent_at=now,
            sent_timezone="UTC",
        )
    )
    await db_session.commit()

    result = await ConversationForkManager.fork_conversation(
        db=db_session,
        parent_chat_id=chat_id,
        message_index=0,
        new_title="  My Custom Fork  ",
    )

    assert result.success
    child_stmt = select(Chat).where(Chat.id == result.new_chat_id)
    child_result = await db_session.execute(child_stmt)
    child_chat = child_result.scalar_one()
    assert child_chat.title == "My Custom Fork"

    # Verify fork succeeded without checkpoint clone


@pytest.mark.asyncio
async def test_fork_nonexistent_parent_returns_error(db_session, test_user, monkeypatch) -> None:
    """Fork from nonexistent parent chat returns error result."""
    monkeypatch.setattr(
        "app.services.chat.conversation_fork_manager.get_checkpointer",
        lambda: None,
        raising=False,
    )
    try:
        from app import platform_utils

        monkeypatch.setattr(platform_utils, "get_checkpointer", lambda: None)
    except Exception:
        pass

    result = await ConversationForkManager.fork_conversation(
        db=db_session,
        parent_chat_id="nonexistent-id-12345",
        message_index=0,
    )

    assert not result.success
    assert result.new_chat_id is None
    assert "not found" in (result.error or "").lower()


@pytest.mark.asyncio
async def test_fork_generates_title_from_empty_content(db_session, test_user, monkeypatch) -> None:
    """Fork generates fallback title when fork message has no content."""
    monkeypatch.setattr(
        "app.services.chat.conversation_fork_manager.get_checkpointer",
        lambda: None,
        raising=False,
    )
    try:
        from app import platform_utils

        monkeypatch.setattr(platform_utils, "get_checkpointer", lambda: None)
    except Exception:
        pass

    chat_id = str(uuid4())
    parent = Chat(id=chat_id, title="Research Chat")
    db_session.add(parent)

    now = datetime.now(timezone.utc)
    db_session.add(
        Message(
            id=str(uuid4()),
            chat_id=chat_id,
            role="user",
            content="",
            sent_at=now,
            sent_timezone="UTC",
        )
    )
    await db_session.commit()

    result = await ConversationForkManager.fork_conversation(
        db=db_session,
        parent_chat_id=chat_id,
        message_index=0,
    )

    assert result.success
    child_stmt = select(Chat).where(Chat.id == result.new_chat_id)
    child_result = await db_session.execute(child_stmt)
    child_chat = child_result.scalar_one()
    assert "Branch from:" in child_chat.title
