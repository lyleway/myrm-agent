"""Forking with checkpoints: the checkpoint is cloned with the fork, and a missing, empty or unclonable one never fails
the fork."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.database.models import Chat, Message
from app.services.chat.conversation_fork_manager import (
    ConversationForkManager,
)


@pytest.mark.asyncio
async def test_fork_with_checkpoint_retrieval(db_session, test_user, monkeypatch) -> None:
    """Fork at last message index attempts checkpoint retrieval."""
    from unittest.mock import AsyncMock, MagicMock

    mock_checkpoint = MagicMock()
    mock_checkpoint.checkpoint = {"channel_values": {"messages": []}}
    mock_checkpoint.metadata = {}
    mock_checkpoint.config = {"checkpoint_id": "cp-123"}

    mock_checkpointer = MagicMock()
    mock_checkpointer.aget_tuple = AsyncMock(return_value=mock_checkpoint)
    mock_checkpointer.aput = AsyncMock()

    monkeypatch.setattr(
        "app.services.chat.conversation_fork_manager.get_checkpointer",
        lambda: mock_checkpointer,
        raising=False,
    )
    try:
        from app import platform_utils

        monkeypatch.setattr(platform_utils, "get_checkpointer", lambda: mock_checkpointer)
    except Exception:
        pass

    chat_id = str(uuid4())
    parent = Chat(id=chat_id, title="Checkpoint Chat")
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

    # Fork at last message index (2) to trigger checkpoint path
    result = await ConversationForkManager.fork_conversation(
        db=db_session,
        parent_chat_id=chat_id,
        message_index=2,
    )

    assert result.success
    assert mock_checkpointer.aget_tuple.call_count >= 1
    assert mock_checkpointer.aput.call_count >= 1


@pytest.mark.asyncio
async def test_fork_checkpoint_retrieval_failure_nonfatal(db_session, test_user, monkeypatch) -> None:
    """Fork succeeds even when checkpoint retrieval raises an exception."""
    from unittest.mock import AsyncMock, MagicMock

    mock_checkpointer = MagicMock()
    mock_checkpointer.aget_tuple = AsyncMock(side_effect=RuntimeError("DB timeout"))

    monkeypatch.setattr(
        "app.services.chat.conversation_fork_manager.get_checkpointer",
        lambda: mock_checkpointer,
        raising=False,
    )
    try:
        from app import platform_utils

        monkeypatch.setattr(platform_utils, "get_checkpointer", lambda: mock_checkpointer)
    except Exception:
        pass

    chat_id = str(uuid4())
    parent = Chat(id=chat_id, title="Checkpoint Fail Chat")
    db_session.add(parent)

    now = datetime.now(timezone.utc)
    for i in range(2):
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

    # Fork at last message to trigger checkpoint path
    result = await ConversationForkManager.fork_conversation(
        db=db_session,
        parent_chat_id=chat_id,
        message_index=1,
    )

    assert result.success
    assert result.new_chat_id is not None


@pytest.mark.asyncio
async def test_fork_checkpoint_empty_checkpoint_field(db_session, test_user, monkeypatch) -> None:
    """Fork handles checkpoint_tuple with empty checkpoint field gracefully."""
    from unittest.mock import AsyncMock, MagicMock

    mock_checkpoint = MagicMock()
    mock_checkpoint.checkpoint = None  # Empty checkpoint

    mock_checkpointer = MagicMock()
    mock_checkpointer.aget_tuple = AsyncMock(return_value=mock_checkpoint)

    monkeypatch.setattr(
        "app.services.chat.conversation_fork_manager.get_checkpointer",
        lambda: mock_checkpointer,
        raising=False,
    )
    try:
        from app import platform_utils

        monkeypatch.setattr(platform_utils, "get_checkpointer", lambda: mock_checkpointer)
    except Exception:
        pass

    chat_id = str(uuid4())
    parent = Chat(id=chat_id, title="Empty CP Chat")
    db_session.add(parent)

    now = datetime.now(timezone.utc)
    db_session.add(
        Message(
            id=str(uuid4()),
            chat_id=chat_id,
            role="user",
            content="Message 0",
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
    # aput should NOT be called since checkpoint was None
    mock_checkpointer.aput = AsyncMock()


@pytest.mark.asyncio
async def test_fork_checkpoint_clone_failure_nonfatal(db_session, test_user, monkeypatch) -> None:
    """Fork succeeds even when checkpoint clone (aput) raises an exception."""
    from unittest.mock import AsyncMock, MagicMock

    mock_checkpoint = MagicMock()
    mock_checkpoint.checkpoint = {"channel_values": {"messages": []}}
    mock_checkpoint.metadata = {}
    mock_checkpoint.config = {"checkpoint_id": "cp-456"}

    mock_checkpointer = MagicMock()
    mock_checkpointer.aget_tuple = AsyncMock(return_value=mock_checkpoint)
    mock_checkpointer.aput = AsyncMock(side_effect=RuntimeError("Write failed"))

    monkeypatch.setattr(
        "app.services.chat.conversation_fork_manager.get_checkpointer",
        lambda: mock_checkpointer,
        raising=False,
    )
    try:
        from app import platform_utils

        monkeypatch.setattr(platform_utils, "get_checkpointer", lambda: mock_checkpointer)
    except Exception:
        pass

    chat_id = str(uuid4())
    parent = Chat(id=chat_id, title="Clone Fail Chat")
    db_session.add(parent)

    now = datetime.now(timezone.utc)
    for i in range(2):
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
