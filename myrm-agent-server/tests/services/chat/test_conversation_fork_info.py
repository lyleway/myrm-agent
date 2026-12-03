"""Fork information: a chat's parent and children, the index of its last message, and what deleting a fork's lineage
counts."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.database.models import Chat, ConversationFork, Message
from app.services.chat.conversation_fork_manager import (
    ConversationForkManager,
)


@pytest.mark.asyncio
async def test_get_fork_info_no_fork(db_session, test_user):
    """Test get_fork_info for non-forked chat."""
    chat_id = str(uuid4())
    chat = Chat(
        id=chat_id,
        title="Test Chat",
    )
    db_session.add(chat)
    await db_session.commit()

    fork_info = await ConversationForkManager.get_fork_info(db_session, chat_id)

    assert fork_info.parent_chat_id is None
    assert fork_info.fork_point is None
    assert len(fork_info.children) == 0


@pytest.mark.asyncio
async def test_get_fork_info_with_children(db_session, test_user):
    """Test get_fork_info returns child forks."""
    # Create parent chat
    parent_id = str(uuid4())
    parent_chat = Chat(
        id=parent_id,
        title="Parent Chat",
    )
    db_session.add(parent_chat)

    # Create 2 child forks
    child_ids = []
    for i in range(2):
        child_id = str(uuid4())
        child_chat = Chat(
            id=child_id,
            title=f"Child {i}",
        )
        db_session.add(child_chat)

        fork_record = ConversationFork(
            child_chat_id=child_id,
            parent_chat_id=parent_id,
            fork_checkpoint_id="test-checkpoint",
            fork_message_index=i,
        )
        db_session.add(fork_record)
        child_ids.append(child_id)

    await db_session.commit()

    # Get fork info for parent
    fork_info = await ConversationForkManager.get_fork_info(db_session, parent_id)

    assert fork_info.parent_chat_id is None  # Parent has no parent
    assert len(fork_info.children) == 2
    assert set(c.chat_id for c in fork_info.children) == set(child_ids)


@pytest.mark.asyncio
async def test_get_fork_info_child(db_session, test_user):
    """Test get_fork_info for child chat returns parent."""
    # Create parent and child
    parent_id = str(uuid4())
    child_id = str(uuid4())

    parent_chat = Chat(id=parent_id, title="Parent")
    child_chat = Chat(id=child_id, title="Child")

    db_session.add(parent_chat)
    db_session.add(child_chat)

    fork_record = ConversationFork(
        child_chat_id=child_id,
        parent_chat_id=parent_id,
        fork_checkpoint_id="test-checkpoint",
        fork_message_index=3,
    )
    db_session.add(fork_record)

    await db_session.commit()

    # Get fork info for child
    fork_info = await ConversationForkManager.get_fork_info(db_session, child_id)

    assert fork_info.parent_chat_id == parent_id
    assert fork_info.fork_point == 3
    assert len(fork_info.children) == 0  # Child has no children


@pytest.mark.asyncio
async def test_get_last_message_index_empty_chat(db_session, test_user):
    """get_last_message_index returns None for chat with zero messages."""
    chat_id = str(uuid4())
    chat = Chat(id=chat_id, title="Empty Chat")
    db_session.add(chat)
    await db_session.commit()

    result = await ConversationForkManager.get_last_message_index(db_session, chat_id)
    assert result is None


@pytest.mark.asyncio
async def test_get_last_message_index_single_message(db_session, test_user):
    """get_last_message_index returns 0 for chat with one message."""
    chat_id = str(uuid4())
    chat = Chat(id=chat_id, title="Single Msg Chat")
    db_session.add(chat)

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

    result = await ConversationForkManager.get_last_message_index(db_session, chat_id)
    assert result == 0


@pytest.mark.asyncio
async def test_get_last_message_index_multiple_messages(db_session, test_user):
    """get_last_message_index returns total-1 for chat with N messages."""
    chat_id = str(uuid4())
    chat = Chat(id=chat_id, title="Multi Msg Chat")
    db_session.add(chat)

    now = datetime.now(timezone.utc)
    for i in range(7):
        db_session.add(
            Message(
                id=str(uuid4()),
                chat_id=chat_id,
                role="user" if i % 2 == 0 else "assistant",
                content=f"Message {i}",
                sent_at=now,
                sent_timezone="UTC",
            )
        )
    await db_session.commit()

    result = await ConversationForkManager.get_last_message_index(db_session, chat_id)
    assert result == 6


@pytest.mark.asyncio
async def test_get_fork_info_returns_parent_and_children(db_session, test_user, monkeypatch) -> None:
    """get_fork_info returns correct parent/children for forked chat."""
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
    parent = Chat(id=chat_id, title="Parent Chat")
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

    fork_result = await ConversationForkManager.fork_conversation(
        db=db_session,
        parent_chat_id=chat_id,
        message_index=1,
    )
    assert fork_result.success

    # Query fork info for child
    child_info = await ConversationForkManager.get_fork_info(db_session, fork_result.new_chat_id)
    assert child_info.parent_chat_id == chat_id
    assert child_info.fork_point == 1
    assert child_info.children == []

    # Query fork info for parent
    parent_info = await ConversationForkManager.get_fork_info(db_session, chat_id)
    assert parent_info.parent_chat_id is None
    assert len(parent_info.children) == 1
    assert parent_info.children[0].chat_id == fork_result.new_chat_id


@pytest.mark.asyncio
async def test_get_fork_info_no_forks(db_session, test_user) -> None:
    """get_fork_info returns empty result for chat with no fork relationships."""
    chat_id = str(uuid4())
    chat = Chat(id=chat_id, title="Standalone Chat")
    db_session.add(chat)
    await db_session.commit()

    info = await ConversationForkManager.get_fork_info(db_session, chat_id)
    assert info.parent_chat_id is None
    assert info.fork_point is None
    assert info.children == []


@pytest.mark.asyncio
async def test_delete_fork_lineage_counts_children(db_session, test_user, monkeypatch) -> None:
    """delete_fork_lineage returns correct child count."""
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

    # Create two forks
    r1 = await ConversationForkManager.fork_conversation(
        db=db_session,
        parent_chat_id=chat_id,
        message_index=0,
    )
    r2 = await ConversationForkManager.fork_conversation(
        db=db_session,
        parent_chat_id=chat_id,
        message_index=1,
    )
    assert r1.success and r2.success

    count = await ConversationForkManager.delete_fork_lineage(db_session, chat_id)
    assert count == 2
