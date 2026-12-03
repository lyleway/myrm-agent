"""Forking history: batch cloning and the lineage trace, the empty and zero-index edges with the cycle guard, and
regenerated messages that stay behind."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.database.models import Chat, ConversationFork, Message
from app.services.chat.conversation_fork_manager import (
    ConversationForkManager,
)


@pytest.mark.asyncio
async def test_fork_conversation_batch_cloning_and_lineage_trace(db_session, test_user, monkeypatch) -> None:
    """Verify batch cloning of messages and multi-depth lineage root/depth tracing."""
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

    # 1. Root conversation A with 10 messages
    root_id = str(uuid4())
    root_chat = Chat(id=root_id, title="Root A")
    db_session.add(root_chat)

    now = datetime.now(timezone.utc)
    for i in range(10):
        db_session.add(
            Message(
                id=str(uuid4()),
                chat_id=root_id,
                role="user" if i % 2 == 0 else "assistant",
                content=f"Root Message {i}",
                sent_at=now,
                sent_timezone="UTC",
            )
        )
    await db_session.commit()

    # 2. Fork B from Root A (message_index=5 -> 6 messages cloned in batch)
    res_b = await ConversationForkManager.fork_conversation(
        db=db_session,
        parent_chat_id=root_id,
        message_index=5,
        new_title="Branch B",
    )
    assert res_b.success and res_b.new_chat_id is not None
    chat_b_id = res_b.new_chat_id

    # Verify B has 6 messages cloned
    stmt_b_msgs = select(Message).where(Message.chat_id == chat_b_id)
    res_b_msgs = await db_session.execute(stmt_b_msgs)
    b_messages = res_b_msgs.scalars().all()
    assert len(b_messages) == 6

    # Verify B lineage: parent=A, root=A, depth=1
    fork_info_b = await ConversationForkManager.get_fork_info(db_session, chat_b_id)
    assert fork_info_b.parent_chat_id == root_id
    assert fork_info_b.root_chat_id == root_id
    assert fork_info_b.depth == 1

    # 3. Add extra messages to B and Fork C from B (multi-generation fork)
    for j in range(2):
        db_session.add(
            Message(
                id=str(uuid4()),
                chat_id=chat_b_id,
                role="user",
                content=f"B Message {j}",
                sent_at=now,
                sent_timezone="UTC",
            )
        )
    await db_session.commit()

    res_c = await ConversationForkManager.fork_conversation(
        db=db_session,
        parent_chat_id=chat_b_id,
        message_index=7,
        new_title="Branch C",
    )
    assert res_c.success and res_c.new_chat_id is not None
    chat_c_id = res_c.new_chat_id

    # Verify C lineage: parent=B, root=A, depth=2
    fork_info_c = await ConversationForkManager.get_fork_info(db_session, chat_c_id)
    assert fork_info_c.parent_chat_id == chat_b_id
    assert fork_info_c.root_chat_id == root_id
    assert fork_info_c.depth == 2


@pytest.mark.asyncio
async def test_fork_conversation_empty_or_zero_index_and_cycle_prevention(db_session, test_user, monkeypatch) -> None:
    """Verify edge cases: fork at index 0, cycle prevention guard, and root fallback."""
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

    # 1. Root conversation with single message
    root_id = str(uuid4())
    root_chat = Chat(id=root_id, title="Single Root")
    db_session.add(root_chat)

    now = datetime.now(timezone.utc)
    db_session.add(
        Message(
            id=str(uuid4()),
            chat_id=root_id,
            role="user",
            content="Only Message",
            sent_at=now,
            sent_timezone="UTC",
        )
    )
    await db_session.commit()

    # Fork at index 0
    res_fork = await ConversationForkManager.fork_conversation(
        db=db_session,
        parent_chat_id=root_id,
        message_index=0,
    )
    assert res_fork.success and res_fork.new_chat_id is not None
    forked_id = res_fork.new_chat_id

    # Verify fork info
    fork_info = await ConversationForkManager.get_fork_info(db_session, forked_id)
    assert fork_info.parent_chat_id == root_id
    assert fork_info.root_chat_id == root_id
    assert fork_info.depth == 1
    assert fork_info.fork_point == 0

    # 2. Cycle prevention simulation (manually inject parent pointing to child to simulate dirty data)
    cycle_parent_id = str(uuid4())
    cycle_child_id = str(uuid4())
    db_session.add(Chat(id=cycle_parent_id, title="Cycle Parent"))
    db_session.add(Chat(id=cycle_child_id, title="Cycle Child"))
    # parent -> child, child -> parent
    db_session.add(ConversationFork(child_chat_id=cycle_child_id, parent_chat_id=cycle_parent_id, fork_message_index=0))
    db_session.add(ConversationFork(child_chat_id=cycle_parent_id, parent_chat_id=cycle_child_id, fork_message_index=0))
    await db_session.commit()

    # Querying should terminate cleanly without infinite recursion (child -> parent, depth=1 since parent's parent is child which is already in visited)
    cycle_info = await ConversationForkManager.get_fork_info(db_session, cycle_child_id)
    assert cycle_info.parent_chat_id == cycle_parent_id
    assert cycle_info.depth == 1


@pytest.mark.asyncio
async def test_fork_conversation_filters_inactive_regenerated_messages(
    db_session,
    test_user,
    monkeypatch,
) -> None:
    """Verify fork strictly filters out inactive/discarded sibling messages from regenerations."""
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

    parent_id = str(uuid4())
    parent_chat = Chat(id=parent_id, title="Chat with Regenerations")
    db_session.add(parent_chat)

    now = datetime.now(timezone.utc)
    # Turn 0: User message (active)
    msg_u0 = Message(
        id=str(uuid4()),
        chat_id=parent_id,
        role="user",
        content="Question 0",
        sent_at=now,
        sent_timezone="UTC",
        is_active=True,
    )
    # Turn 0: Assistant attempt 1 (inactive, discarded)
    msg_a0_old1 = Message(
        id=str(uuid4()),
        chat_id=parent_id,
        role="assistant",
        content="Attempt 1 (bad)",
        sent_at=now,
        sent_timezone="UTC",
        sibling_group_id="sib_0",
        is_active=False,
    )
    # Turn 0: Assistant attempt 2 (inactive, discarded)
    msg_a0_old2 = Message(
        id=str(uuid4()),
        chat_id=parent_id,
        role="assistant",
        content="Attempt 2 (bad)",
        sent_at=now,
        sent_timezone="UTC",
        sibling_group_id="sib_0",
        is_active=False,
    )
    # Turn 0: Assistant attempt 3 (active, accepted)
    msg_a0_active = Message(
        id=str(uuid4()),
        chat_id=parent_id,
        role="assistant",
        content="Attempt 3 (good)",
        sent_at=now,
        sent_timezone="UTC",
        sibling_group_id="sib_0",
        is_active=True,
    )
    # Turn 1: User message (active)
    msg_u1 = Message(
        id=str(uuid4()),
        chat_id=parent_id,
        role="user",
        content="Question 1",
        sent_at=now,
        sent_timezone="UTC",
        is_active=True,
    )
    # Turn 1: Assistant response (active)
    msg_a1 = Message(
        id=str(uuid4()),
        chat_id=parent_id,
        role="assistant",
        content="Answer 1",
        sent_at=now,
        sent_timezone="UTC",
        is_active=True,
    )

    db_session.add_all([msg_u0, msg_a0_old1, msg_a0_old2, msg_a0_active, msg_u1, msg_a1])
    await db_session.commit()

    # Total active messages in parent is 4 (u0, a0_active, u1, a1).
    last_idx = await ConversationForkManager.get_last_message_index(db_session, parent_id)
    assert last_idx == 3  # 0..3

    # Fork at active index 1 (should include only u0 and a0_active, NOT old1 or old2)
    res = await ConversationForkManager.fork_conversation(
        db=db_session,
        parent_chat_id=parent_id,
        message_index=1,
    )
    assert res.success is True
    assert res.new_chat_id is not None
    child_id = res.new_chat_id

    # Verify messages in child chat
    child_msgs_res = await db_session.execute(select(Message).where(Message.chat_id == child_id).order_by(Message.created_at))
    child_msgs = child_msgs_res.scalars().all()

    assert len(child_msgs) == 2
    assert child_msgs[0].content == "Question 0"
    assert child_msgs[0].role == "user"
    assert child_msgs[0].is_active is True
    assert child_msgs[0].sibling_group_id is None

    assert child_msgs[1].content == "Attempt 3 (good)"
    assert child_msgs[1].role == "assistant"
    assert child_msgs[1].is_active is True
    assert child_msgs[1].sibling_group_id is None

    # Verify attempt 1 and attempt 2 were NOT cloned into child chat
    all_contents = [m.content for m in child_msgs]
    assert "Attempt 1 (bad)" not in all_contents
    assert "Attempt 2 (bad)" not in all_contents
