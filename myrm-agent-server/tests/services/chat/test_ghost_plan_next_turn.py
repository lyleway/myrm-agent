"""The turn after a history change is not led by a plan the change removed, and still is by one only the file holds.

[INPUT]
- tests.support.plan_turn (POS: a real agent turn over a scripted model that counts the calls it is asked)
- app.services.chat.chat_service::ChatService (POS: the history changes: IM /retry calls retry_last_turn, the web client regenerates)
- tests.support.branch_plan (POS: the chat rows a turn is saved as)
- myrm_agent_harness.agent.meta_tools.progress.storage (POS: the per-chat todo list the next turn loads)

[OUTPUT]
- After a change removes the turn that wrote the plan, the next turn makes as many model calls as a turn with no plan.
- Left in the file, the same plan makes the next turn ask the model more often: the ghost plan.
- After an IM retry, a plan only the file holds still leads the next turn.

[POS]
tests/services/chat/test_ghost_plan_next_turn.py; what the next turn loads is the plan file: ``todo_write`` mounts for it and the
completion check refuses to let the model finish while it lists unfinished steps, so what a history change does to the
file shows as how often the model is asked. The next turn writes a note and answers "finished"; every count is
compared with a turn of the same script, never with a fixed number.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from myrm_agent_harness.agent.background_worker.registry import reset_idle_task_registry_for_tests
from myrm_agent_harness.agent.meta_tools.progress.schemas import TodoItem, TodoStatus, TodoStore
from myrm_agent_harness.agent.meta_tools.progress.storage import todos_path, write_todos_sync_to_workspace
from myrm_agent_harness.agent.middlewares._session_context import clear_active_tools_for_tests
from myrm_agent_harness.runtime.context.tree_state import PLAN_SLOT_KEY

from app.database.dto import MessageDTO
from app.services.chat.chat_service import ChatService
from tests.support.branch_plan import message_row, seed_chat
from tests.support.plan_turn import FINISHED, PlanTurnModel, run_turn, write_file_call, write_plan_call
from tests.support.policy_sqlite import PolicyDb

pytestmark = pytest.mark.usefixtures("rewind_collaborators")

CHAT_ID = "chat-ghost-plan-next-turn"
FIRST_ROW_AT = datetime(2025, 1, 1, 12, 0, 0)
UNFINISHED = [("1", "Read the module", "in_progress"), ("2", "Write the change", "pending")]
HistoryChange = Callable[[], Awaitable[object]]


@pytest.fixture(autouse=True)
def _each_turn_starts_clean() -> Iterator[None]:
    # The idle-task registry binds to the first storage root and event loop it sees; the tool registry outlives a run.
    reset_idle_task_registry_for_tests()
    yield
    clear_active_tools_for_tests()
    reset_idle_task_registry_for_tests()


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The directory the chat's runs work in; the sync finds it through the chat's project or workspace."""
    root = tmp_path / "workspace"
    root.mkdir()

    async def _the_chat_runs_here(chat_id: str) -> str:
        return str(root)

    monkeypatch.setattr("app.services.chat.chat_todo_sync._resolve_workspace_root_safely", _the_chat_runs_here)
    return root


async def _calls_of_a_turn_in(tmp_path: Path, workspace: Path) -> int:
    """How often the model is asked in a turn that does not plan on its own: ``todo_write`` loads only for a plan file.

    The turn writes a note before it says it is finished, because only a run that wrote something is held to its plan.
    """
    note = f"note-{len(list(workspace.glob('note-*.md')))}.md"
    model = PlanTurnModel(script=[write_file_call("write-note", note), FINISHED])
    await run_turn(tmp_path, workspace, CHAT_ID, model, planning=False)
    return model.calls


async def _calls_of_a_turn_with_no_plan(tmp_path: Path) -> int:
    empty = tmp_path / "no-plan-workspace"
    empty.mkdir()
    return await _calls_of_a_turn_in(tmp_path, empty)


def _two_turns(second_answer_extra_data: dict[str, object] | None) -> list[MessageDTO]:
    at = [FIRST_ROW_AT + timedelta(seconds=second) for second in range(4)]
    return [
        message_row(CHAT_ID, "u1", "user", at[0], content="Q1"),
        message_row(CHAT_ID, "a1", "assistant", at[1], content="A1"),
        message_row(CHAT_ID, "u2", "user", at[2], content="Q2"),
        message_row(CHAT_ID, "a2", "assistant", at[3], content="A2", extra_data=second_answer_extra_data),
    ]


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda: ChatService.regenerate_last_turn(CHAT_ID), id="web-regenerate"),
        pytest.param(lambda: ChatService.retry_last_turn(CHAT_ID), id="im-retry"),
    ],
)
async def test_the_turn_after_a_change_that_removes_the_plan_asks_the_model_as_often_as_a_turn_with_no_plan(
    tmp_path: Path, workspace: Path, policy_db: PolicyDb, change: HistoryChange
) -> None:
    wrote_the_plan = PlanTurnModel(script=[write_plan_call("call-1", UNFINISHED), FINISHED])
    saved = await run_turn(tmp_path, workspace, CHAT_ID, wrote_the_plan, planning=True)
    assert PLAN_SLOT_KEY in saved, "the turn that wrote the plan did not save it with its message"
    await seed_chat(policy_db, CHAT_ID, _two_turns(saved))
    assert todos_path(str(workspace), CHAT_ID).is_file()

    with_the_plan_left_in_the_file = await _calls_of_a_turn_in(tmp_path, workspace)
    await change()
    after_the_change = await _calls_of_a_turn_in(tmp_path, workspace)
    with_no_plan = await _calls_of_a_turn_with_no_plan(tmp_path)

    assert with_the_plan_left_in_the_file > with_no_plan, (
        "an unfinished plan in the file did not change how often the model is asked"
    )
    assert after_the_change == with_no_plan


async def test_a_plan_only_the_file_has_still_leads_the_turn_after_an_im_retry(
    tmp_path: Path, workspace: Path, policy_db: PolicyDb
) -> None:
    only_in_the_file = TodoStore(
        goal="Written by a scheduled run",
        revision=1,
        todos=[TodoItem(id=item_id, content=content, status=TodoStatus(status)) for item_id, content, status in UNFINISHED],
    )
    write_todos_sync_to_workspace(str(workspace), only_in_the_file, CHAT_ID)
    await seed_chat(policy_db, CHAT_ID, _two_turns(None))

    before = await _calls_of_a_turn_in(tmp_path, workspace)
    await ChatService.retry_last_turn(CHAT_ID)
    after = await _calls_of_a_turn_in(tmp_path, workspace)

    assert todos_path(str(workspace), CHAT_ID).is_file()
    assert after == before
    assert before > await _calls_of_a_turn_with_no_plan(tmp_path)
