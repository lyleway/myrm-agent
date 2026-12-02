"""A history change that arrives while a turn runs leaves the plan that turn is writing alone.

[INPUT]
- tests.support.plan_turn (POS: a real agent turn over a scripted model, with the real ``todo_write`` and collector)
- app.services.chat.chat_service::ChatService (POS: the five history changes that do not hold the chat: retry, regenerate, undo, truncate, sibling switch)
- app.services.agent.turn_lease::hold_chat (POS: how a running turn holds its chat while it runs)
- tests.support.branch_plan (POS: the chat rows a turn is saved as)

[OUTPUT]
- A history change during a turn does not rewrite or delete the plan the turn wrote, whichever of the five it is.
- The turn's saved plan and the plan file are the same afterwards.
- The realign skips only while a turn runs in the chat (it holds the chat, or an IM turn the gateway cannot see runs);
  a caller that holds the chat for the change itself still realigns.

[POS]
tests/services/chat/test_history_change_during_turn.py; the turn writes its plan, a history change arrives before the
turn's next model call, and the turn then updates one of its steps. A change that realigned the file from the messages
persisted so far would delete (or replace) the list the turn is working on, and the update would land on nothing.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.messages.tool import tool_call
from langchain_core.outputs import ChatResult
from myrm_agent_harness.agent.background_worker.registry import reset_idle_task_registry_for_tests
from myrm_agent_harness.agent.meta_tools.progress.schemas import TodoItem, TodoStatus, TodoStore
from myrm_agent_harness.agent.meta_tools.progress.storage import read_todos_sync_from_workspace, write_todos_sync_to_workspace
from myrm_agent_harness.agent.middlewares._session_context import clear_active_tools_for_tests
from myrm_agent_harness.api import fold_branch_todo_state
from myrm_agent_harness.runtime.context.tree_state import PLAN_SLOT_KEY

from app.database.dto import MessageDTO
from app.services.agent.adaptive_wakeup.chat_busy import set_chat_busy_probe
from app.services.agent.gateway import AgentGateway
from app.services.agent.turn_lease import hold_chat
from app.services.chat.chat_service import ChatService
from app.services.chat.chat_todo_sync import sync_workspace_todos_for_active_branch
from tests.support.branch_plan import assistant_message, message_row, saved_extra_data, seed_chat
from tests.support.plan_turn import FINISHED, PlanTurnModel, run_turn, write_plan_call
from tests.support.policy_sqlite import PolicyDb

pytestmark = pytest.mark.usefixtures("rewind_collaborators")

CHAT_ID = "chat-history-change-during-turn"
FIRST_ROW_AT = datetime(2025, 1, 1, 12, 0, 0)
EARLIER_PLAN = [("1", "Read the module", "in_progress"), ("2", "Write the change", "pending")]
TURN_PLAN = [("b1", "Draft the summary", "in_progress"), ("b2", "Review the draft", "pending")]
HistoryChange = Callable[[], Awaitable[object]]


class ModelOpenToAChange(PlanTurnModel):
    """A scripted model that lets something else happen to the chat just before it answers call ``at_call``."""

    at_call: int
    during_the_turn: Callable[[], Awaitable[object]]

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: object = None,
        **kwargs: object,
    ) -> ChatResult:
        if self.calls == self.at_call:
            await self.during_the_turn()
        return self._generate(messages, stop, run_manager, **kwargs)


def _store(items: list[tuple[str, str, str]]) -> TodoStore:
    return TodoStore(
        goal="Test plan",
        revision=1,
        todos=[TodoItem(id=item_id, content=content, status=TodoStatus(status)) for item_id, content, status in items],
    )


def _update_a_step() -> AIMessage:
    """The model completes the first step of its plan, which only works while the plan is still in the file."""
    args = {"merge": True, "todos": [{"id": "b1", "status": "completed"}]}
    return AIMessage(content="", tool_calls=[tool_call(name="todo_write", args=args, id="update-b1")])


@pytest.fixture(autouse=True)
def _each_turn_starts_clean() -> Iterator[None]:
    # The idle-task registry binds to the first storage root and event loop it sees; the tool registry outlives a run.
    reset_idle_task_registry_for_tests()
    yield
    clear_active_tools_for_tests()
    reset_idle_task_registry_for_tests()


class ImTurnRunning:
    """A chat busy probe that sees an IM turn the gateway does not know about."""

    def is_busy(self, chat_id: str) -> bool:
        return chat_id == CHAT_ID


@pytest.fixture(autouse=True)
def _gateway() -> Iterator[None]:
    """A private gateway standing in for the process-wide one, so no reservation leaks between tests."""
    with patch("app.services.agent.turn_lease.lease.get_agent_gateway", return_value=AgentGateway()):
        yield


@pytest.fixture(autouse=True)
def _no_im_turn() -> Iterator[None]:
    """The busy probe is process-wide state: start every test without one and leave none behind."""
    set_chat_busy_probe(None)
    yield
    set_chat_busy_probe(None)


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The directory the chat's runs work in; the realign finds it through the chat's project or workspace."""
    root = tmp_path / "workspace"
    root.mkdir()

    async def _the_chat_runs_here(chat_id: str) -> str:
        return str(root)

    monkeypatch.setattr("app.services.chat.chat_todo_sync._resolve_workspace_root_safely", _the_chat_runs_here)
    return root


def _history(second_answer_extra_data: dict[str, object] | None, *, siblings: bool = False) -> list[MessageDTO]:
    """Two saved turns; the second answer carries the plan, and with ``siblings`` it has an inactive alternative."""
    at = [FIRST_ROW_AT + timedelta(seconds=second) for second in range(5)]
    group = "answer-group" if siblings else None
    rows = [
        message_row(CHAT_ID, "u1", "user", at[0], content="Q1"),
        message_row(CHAT_ID, "a1", "assistant", at[1], content="A1"),
        message_row(CHAT_ID, "u2", "user", at[2], content="Q2"),
        message_row(CHAT_ID, "a2", "assistant", at[3], content="A2", extra_data=second_answer_extra_data, sibling_group_id=group),
    ]
    if siblings:
        rows.append(
            message_row(CHAT_ID, "a2-other", "assistant", at[4], content="A2 other", sibling_group_id=group, is_active=False)
        )
    return rows


@pytest.mark.parametrize(
    ("change", "siblings"),
    [
        pytest.param(lambda: ChatService.regenerate_last_turn(CHAT_ID), False, id="web-regenerate"),
        pytest.param(lambda: ChatService.switch_sibling(CHAT_ID, "answer-group", "a2-other"), True, id="web-switch-sibling"),
        pytest.param(lambda: ChatService.truncate_after_message(CHAT_ID, "u2"), False, id="web-truncate"),
        pytest.param(lambda: ChatService.retry_last_turn(CHAT_ID), False, id="im-retry"),
        pytest.param(lambda: ChatService.undo_last_turn(CHAT_ID), False, id="im-undo"),
    ],
)
async def test_a_history_change_during_a_turn_leaves_the_plan_the_turn_writes_alone(
    tmp_path: Path, workspace: Path, policy_db: PolicyDb, change: HistoryChange, siblings: bool
) -> None:
    earlier = await run_turn(
        tmp_path, workspace, CHAT_ID, PlanTurnModel(script=[write_plan_call("call-1", EARLIER_PLAN), FINISHED]), planning=True
    )
    assert PLAN_SLOT_KEY in earlier, "the turn that wrote the earlier plan did not save it with its message"
    await seed_chat(policy_db, CHAT_ID, _history(earlier, siblings=siblings))

    model = ModelOpenToAChange(
        script=[write_plan_call("write-b", TURN_PLAN), _update_a_step(), FINISHED], at_call=1, during_the_turn=change
    )
    async with hold_chat(CHAT_ID):
        saved = await run_turn(tmp_path, workspace, CHAT_ID, model, planning=True)

    in_the_file = read_todos_sync_from_workspace(str(workspace), CHAT_ID)
    assert in_the_file is not None, "the history change deleted the plan the running turn had written"
    in_the_file_as_pairs = [(todo.id, todo.status) for todo in in_the_file.todos]
    assert in_the_file_as_pairs == [("b1", TodoStatus.COMPLETED), ("b2", TodoStatus.PENDING)]
    in_the_saved_message = fold_branch_todo_state([assistant_message(CHAT_ID, extra_data=saved)])
    assert in_the_saved_message is not None
    assert [(todo.id, todo.status) for todo in in_the_saved_message.todos] == in_the_file_as_pairs


async def _ids_in_the_file_after_a_realign(workspace: Path, *, caller_holds_chat: bool) -> list[str]:
    """The plan ids the file lists after a realign from a branch whose plan (EARLIER_PLAN) differs from the file's."""
    write_todos_sync_to_workspace(str(workspace), _store(TURN_PLAN), CHAT_ID)
    branch_plan = assistant_message(CHAT_ID, extra_data=saved_extra_data(_store(EARLIER_PLAN)))
    with patch("app.services.chat.chat_service.ChatService.get_all_messages", new_callable=AsyncMock) as messages:
        messages.return_value = [branch_plan]
        await sync_workspace_todos_for_active_branch(CHAT_ID, had_branch_plan=True, caller_holds_chat=caller_holds_chat)
    realigned = read_todos_sync_from_workspace(str(workspace), CHAT_ID)
    assert realigned is not None
    return [todo.id for todo in realigned.todos]


async def test_the_realign_skips_while_a_turn_holds_the_chat(workspace: Path) -> None:
    async with hold_chat(CHAT_ID):
        assert await _ids_in_the_file_after_a_realign(workspace, caller_holds_chat=False) == ["b1", "b2"]


async def test_the_realign_runs_again_once_the_turn_has_ended(workspace: Path) -> None:
    async with hold_chat(CHAT_ID):
        await _ids_in_the_file_after_a_realign(workspace, caller_holds_chat=False)

    assert await _ids_in_the_file_after_a_realign(workspace, caller_holds_chat=False) == ["1", "2"]


async def test_a_caller_that_holds_the_chat_for_the_change_realigns_while_it_holds(workspace: Path) -> None:
    async with hold_chat(CHAT_ID):
        assert await _ids_in_the_file_after_a_realign(workspace, caller_holds_chat=True) == ["1", "2"]


async def test_the_realign_skips_while_an_im_turn_runs(workspace: Path) -> None:
    set_chat_busy_probe(ImTurnRunning())
    assert await _ids_in_the_file_after_a_realign(workspace, caller_holds_chat=False) == ["b1", "b2"]
