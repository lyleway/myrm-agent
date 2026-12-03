"""A focus flush takes the plan file along with the messages: the chat starts again from an empty context.

[INPUT]
- app.services.chat.chat_service::ChatService (POS: the focus flush, which soft-deletes every message of a chat)
- app.services.chat.chat_todo_sync::resolve_session_todo_store (POS: the plan the next turn reads: the file first, the plan saved with the branch after it)
- app.services.agent.turn_lease::hold_chat (POS: how a running turn holds its chat while it runs)
- tests.support.branch_plan (POS: the chat rows a turn is saved as)
- tests.services.chat.disposal_support::install_spies (POS: the teardown steps outside the database, which are not under test here)

[OUTPUT]
- A flush removes the plan file, whether the flushed branch had saved the plan or only the file held it.
- The flushed chat has no plan afterwards, so the next turn starts without one.
- A flush that arrives while a turn runs leaves the file to that turn.

[POS]
tests/services/chat/test_focus_flush_plan.py; the plan file lives in the workspace, which a flush keeps. A flush that only
emptied the messages left a list the next turn still read first and went on working on, in a chat that was meant to be fresh.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from myrm_agent_harness.agent.meta_tools.progress.schemas import TodoItem, TodoStatus, TodoStore
from myrm_agent_harness.agent.meta_tools.progress.storage import read_todos_sync_from_workspace, write_todos_sync_to_workspace

from app.services.agent.turn_lease import hold_chat
from app.services.chat.chat_service import ChatService
from app.services.chat.chat_todo_sync import resolve_session_todo_store
from tests.services.chat.disposal_support import install_spies
from tests.support.branch_plan import message_row, saved_extra_data, seed_chat
from tests.support.policy_sqlite import PolicyDb

pytestmark = pytest.mark.usefixtures("private_gateway", "no_im_turn")

CHAT_ID = "chat-focus-flush-plan"
FIRST_ROW_AT = datetime(2025, 1, 1, 12, 0, 0)
PLAN = [("1", "Read the module", "in_progress"), ("2", "Write the change", "pending")]


@pytest.fixture(autouse=True)
def _teardown_steps_outside_the_database(monkeypatch: pytest.MonkeyPatch) -> None:
    install_spies(monkeypatch)


def _store() -> TodoStore:
    return TodoStore(
        goal="Test plan",
        revision=1,
        todos=[TodoItem(id=item_id, content=content, status=TodoStatus(status)) for item_id, content, status in PLAN],
    )


async def _seed_flushable_chat(db: PolicyDb, workspace: Path, *, plan_on_the_branch: bool) -> None:
    """A chat with one answered question and the plan file in its workspace; the answer saves the plan when asked to."""
    answer_extra_data = saved_extra_data(_store()) if plan_on_the_branch else None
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
    write_todos_sync_to_workspace(str(workspace), _store(), CHAT_ID)


@pytest.mark.parametrize("plan_on_the_branch", [True, False], ids=["plan-saved-with-the-branch", "plan-only-in-the-file"])
async def test_a_flush_removes_the_plan_file(workspace: Path, policy_db: PolicyDb, plan_on_the_branch: bool) -> None:
    await _seed_flushable_chat(policy_db, workspace, plan_on_the_branch=plan_on_the_branch)

    assert await ChatService.focus_flush_session(CHAT_ID) is True

    assert read_todos_sync_from_workspace(str(workspace), CHAT_ID) is None, "the flush left the plan the next turn reads first"
    assert await resolve_session_todo_store(CHAT_ID) is None


async def test_a_flush_during_a_turn_leaves_the_file_to_the_turn(workspace: Path, policy_db: PolicyDb) -> None:
    await _seed_flushable_chat(policy_db, workspace, plan_on_the_branch=True)

    async with hold_chat(CHAT_ID):
        assert await ChatService.focus_flush_session(CHAT_ID) is True

    assert read_todos_sync_from_workspace(str(workspace), CHAT_ID) is not None, "the flush deleted the plan of a running turn"


async def test_a_flush_of_a_chat_that_does_not_exist_touches_no_plan_file(workspace: Path, policy_db: PolicyDb) -> None:
    write_todos_sync_to_workspace(str(workspace), _store(), CHAT_ID)

    assert await ChatService.focus_flush_session(CHAT_ID) is False

    assert read_todos_sync_from_workspace(str(workspace), CHAT_ID) is not None
