"""A save that replaces the messages of a chat realigns the plan file with the messages the chat now holds.

[INPUT]
- app.services.chat.chat_service::ChatService (POS: the chat save, which replaces every message of an existing chat)
- app.services.chat.chat_todo_sync::resolve_session_todo_store (POS: the plan the next turn reads: the file first, the plan saved with the branch after it)
- app.services.agent.turn_lease::hold_chat (POS: how a running turn holds its chat while it runs)
- tests.support.branch_plan (POS: the chat rows a turn is saved as)

[OUTPUT]
- A save whose messages carry no plan removes the plan file the replaced messages left.
- A save whose messages carry another plan writes that plan to the file.
- A save of a chat whose branch never held a plan leaves the file alone: it is the only copy.
- A save that arrives while a turn runs leaves the file to that turn.
- A save that creates the chat writes no file: the plan saved with the messages answers until a turn writes one.

[POS]
tests/services/chat/test_chat_save_plan.py; ``POST /chats/`` deletes every message of an existing chat and stores the
list it was sent, while the plan file lives in the workspace, which a save keeps. A save that only replaced the messages
left a list the next turn still read first and went on working on, in a conversation that no longer had that plan.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from myrm_agent_harness.agent.meta_tools.progress.schemas import TodoItem, TodoStatus, TodoStore
from myrm_agent_harness.agent.meta_tools.progress.storage import read_todos_sync_from_workspace, write_todos_sync_to_workspace

from app.database.dto import ChatCreate, MessageCreate
from app.services.agent.turn_lease import hold_chat
from app.services.chat.chat_service import ChatService
from app.services.chat.chat_todo_sync import resolve_session_todo_store
from tests.support.branch_plan import message_row, saved_extra_data, seed_chat
from tests.support.policy_sqlite import PolicyDb

pytestmark = pytest.mark.usefixtures("private_gateway", "no_im_turn")

CHAT_ID = "chat-save-plan"
FIRST_ROW_AT = datetime(2025, 1, 1, 12, 0, 0)
OLD_PLAN = [("1", "Read the module", "in_progress"), ("2", "Write the change", "pending")]
NEW_PLAN = [("1", "Write the report", "pending")]


def _store(plan: list[tuple[str, str, str]]) -> TodoStore:
    return TodoStore(
        goal="Test plan",
        revision=1,
        todos=[TodoItem(id=item_id, content=content, status=TodoStatus(status)) for item_id, content, status in plan],
    )


async def _seed_chat_with_plan_file(db: PolicyDb, workspace: Path, *, plan_on_the_branch: bool) -> None:
    """A chat with one answered question and the old plan file in its workspace; the answer saves the plan when asked to."""
    answer_extra_data = saved_extra_data(_store(OLD_PLAN)) if plan_on_the_branch else None
    await seed_chat(
        db,
        CHAT_ID,
        [
            message_row(CHAT_ID, "u1", "user", FIRST_ROW_AT, content="Q1"),
            message_row(
                CHAT_ID, "a1", "assistant", FIRST_ROW_AT + timedelta(seconds=1), content="A1", extra_data=answer_extra_data
            ),
        ],
    )
    write_todos_sync_to_workspace(str(workspace), _store(OLD_PLAN), CHAT_ID)


def _save_with_answer(*, answer_metadata: dict[str, object] | None) -> ChatCreate:
    """The save a client sends: the whole conversation, here one new question and its answer."""
    return ChatCreate(
        chat_id=CHAT_ID,
        messages=[
            MessageCreate(messageId="u2", chatId=CHAT_ID, role="user", content="Q2"),
            MessageCreate(messageId="a2", chatId=CHAT_ID, role="assistant", content="A2", metadata=answer_metadata),
        ],
    )


async def test_a_save_whose_messages_carry_no_plan_removes_the_plan_file(workspace: Path, policy_db: PolicyDb) -> None:
    await _seed_chat_with_plan_file(policy_db, workspace, plan_on_the_branch=True)

    await ChatService.create_or_update_chat(_save_with_answer(answer_metadata=None))

    assert read_todos_sync_from_workspace(str(workspace), CHAT_ID) is None, "the save left a plan its messages no longer hold"
    assert await resolve_session_todo_store(CHAT_ID) is None


async def test_a_save_whose_messages_carry_another_plan_writes_that_plan_to_the_file(
    workspace: Path, policy_db: PolicyDb
) -> None:
    await _seed_chat_with_plan_file(policy_db, workspace, plan_on_the_branch=True)

    await ChatService.create_or_update_chat(_save_with_answer(answer_metadata=saved_extra_data(_store(NEW_PLAN))))

    store = read_todos_sync_from_workspace(str(workspace), CHAT_ID)
    assert store is not None
    assert [(item.id, item.content) for item in store.todos] == [("1", "Write the report")], "the file kept the replaced plan"


async def test_a_save_of_a_chat_whose_branch_never_held_a_plan_keeps_the_file(workspace: Path, policy_db: PolicyDb) -> None:
    await _seed_chat_with_plan_file(policy_db, workspace, plan_on_the_branch=False)

    await ChatService.create_or_update_chat(_save_with_answer(answer_metadata=None))

    store = read_todos_sync_from_workspace(str(workspace), CHAT_ID)
    assert store is not None, "the save deleted the only copy of a plan the branch never held"
    assert [item.id for item in store.todos] == ["1", "2"]


async def test_a_save_during_a_turn_leaves_the_file_to_the_turn(workspace: Path, policy_db: PolicyDb) -> None:
    await _seed_chat_with_plan_file(policy_db, workspace, plan_on_the_branch=True)

    async with hold_chat(CHAT_ID):
        await ChatService.create_or_update_chat(_save_with_answer(answer_metadata=None))

    assert read_todos_sync_from_workspace(str(workspace), CHAT_ID) is not None, "the save deleted the plan of a running turn"


async def test_a_save_that_creates_the_chat_writes_no_plan_file(workspace: Path, policy_db: PolicyDb) -> None:
    await ChatService.create_or_update_chat(_save_with_answer(answer_metadata=saved_extra_data(_store(NEW_PLAN))))

    assert read_todos_sync_from_workspace(str(workspace), CHAT_ID) is None
    store = await resolve_session_todo_store(CHAT_ID)
    assert store is not None
    assert [(item.id, item.content) for item in store.todos] == [("1", "Write the report")]
