"""A history change leaves the workspace todo list as the branch it leaves: no ghost plan, and no list deleted that the branch never held.

[INPUT]
- app.services.chat.chat_service::ChatService (POS: the history changes under test: retry and undo, which IM /retry and /undo
  call; regenerate, switch sibling, truncate and rewind, which the web client calls)
- tests.support.policy_sqlite::PolicyDb (POS: a file database running the production transaction policy)
- tests.support.branch_plan::saved_extra_data (POS: the extra_data the collector saves for a turn that wrote a plan)
- myrm_agent_harness.agent.meta_tools.progress.storage (POS: the per-chat todo list the agent reads next turn)

[OUTPUT]
- S1: a plan created in the turn a history change removes does not survive in the file.
- S2: a history change back to an earlier plan state rewrites the file to that plan.
- S3: a history change to an empty conversation removes the file.
- S4: a chat that never had a plan gets no file.
- S5: a chat whose plan lives only in its file (IM, scheduled task, older chat) keeps it.
- A sibling switch moves the file to the plan of the sibling it shows, in both directions.

[POS]
tests/services/chat/test_chat_todo_reconcile.py; the real history changes over a real database and the real fold, with only
the workspace location fixed. A rule that deletes the file when the branch holds no plan passes S1 and fails S5; one that
only skips passes S5 and fails S1; the rule that tells the two apart passes both.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from myrm_agent_harness.agent.meta_tools.progress.schemas import TodoItem, TodoStatus, TodoStore
from myrm_agent_harness.agent.meta_tools.progress.storage import (
    read_todos_sync_from_workspace,
    todos_path,
    write_todos_sync_to_workspace,
)

from app.database.dto import MessageDTO
from app.services.chat.chat_service import ChatService
from tests.support.branch_plan import message_row, saved_extra_data, seed_chat
from tests.support.policy_sqlite import PolicyDb

pytestmark = pytest.mark.usefixtures("rewind_collaborators")

CHAT_ID = "chat-plan-reconcile"
FIRST_ROW_AT = datetime(2025, 1, 1, 12, 0, 0)

HistoryChange = Callable[[], Awaitable[object]]
# Each one removes the second turn (u2, a2) from the active branch; the first turn (u1, a1) stays, except in S3.
SECOND_TURN_REMOVED = [
    pytest.param(lambda: ChatService.retry_last_turn(CHAT_ID), id="retry"),
    pytest.param(lambda: ChatService.regenerate_last_turn(CHAT_ID), id="regenerate"),
    pytest.param(lambda: ChatService.undo_last_turn(CHAT_ID), id="undo"),
    pytest.param(lambda: ChatService.truncate_after_message(CHAT_ID, "u2"), id="truncate"),
    pytest.param(lambda: ChatService.rewind_to_message(CHAT_ID, "u2"), id="rewind"),
]


def _plan(revision: int, *items: tuple[str, TodoStatus]) -> TodoStore:
    todos = [TodoItem(id=item_id, content=f"Step {item_id}", status=status) for item_id, status in items]
    return TodoStore(goal="Ship the change", revision=revision, todos=todos)


def _message(
    message_id: str,
    role: str,
    at_second: int,
    *,
    plan: TodoStore | None = None,
    sibling_group_id: str | None = None,
    is_active: bool = True,
) -> MessageDTO:
    return message_row(
        CHAT_ID,
        message_id,
        role,
        FIRST_ROW_AT + timedelta(seconds=at_second),
        content=message_id.upper(),
        extra_data=saved_extra_data(plan) if plan is not None else None,
        sibling_group_id=sibling_group_id,
        is_active=is_active,
    )


def _two_turns(first_plan: TodoStore | None, second_plan: TodoStore | None) -> list[MessageDTO]:
    return [
        _message("u1", "user", 0),
        _message("a1", "assistant", 1, plan=first_plan),
        _message("u2", "user", 2),
        _message("a2", "assistant", 3, plan=second_plan),
    ]


async def _seed(db: PolicyDb, messages: list[MessageDTO]) -> None:
    await seed_chat(db, CHAT_ID, messages)


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """The directory the chat's runs work in; the sync finds it through the chat's project or workspace."""
    root = tmp_path / "workspace"
    root.mkdir()

    async def _the_chat_runs_here(chat_id: str) -> str:
        return str(root)

    monkeypatch.setattr("app.services.chat.chat_todo_sync._resolve_workspace_root_safely", _the_chat_runs_here)
    return str(root)


def _on_disk(workspace: str) -> TodoStore | None:
    return read_todos_sync_from_workspace(workspace, CHAT_ID)


def _shape(store: TodoStore | None) -> tuple[int, list[tuple[str, TodoStatus]]] | None:
    return None if store is None else (store.revision, [(item.id, item.status) for item in store.todos])


@pytest.mark.parametrize("change", SECOND_TURN_REMOVED)
async def test_s1_a_plan_created_in_the_removed_turn_does_not_survive_in_the_file(
    policy_db: PolicyDb, workspace: str, change: HistoryChange
) -> None:
    created = _plan(1, ("1", TodoStatus.IN_PROGRESS), ("2", TodoStatus.PENDING))
    await _seed(policy_db, _two_turns(None, created))
    write_todos_sync_to_workspace(workspace, created, CHAT_ID)  # what the agent wrote in the turn that is now removed

    await change()

    assert not todos_path(workspace, CHAT_ID).is_file()


@pytest.mark.parametrize("change", SECOND_TURN_REMOVED)
async def test_s2_a_change_back_to_an_earlier_plan_rewrites_the_file_to_it(
    policy_db: PolicyDb, workspace: str, change: HistoryChange
) -> None:
    earlier = _plan(1, ("1", TodoStatus.IN_PROGRESS), ("2", TodoStatus.PENDING))
    later = _plan(2, ("1", TodoStatus.COMPLETED), ("2", TodoStatus.IN_PROGRESS))
    await _seed(policy_db, _two_turns(earlier, later))
    write_todos_sync_to_workspace(workspace, later, CHAT_ID)

    await change()

    assert _shape(_on_disk(workspace)) == (1, [("1", TodoStatus.IN_PROGRESS), ("2", TodoStatus.PENDING)])


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda: ChatService.undo_last_turn(CHAT_ID), id="undo"),
        pytest.param(lambda: ChatService.truncate_after_message(CHAT_ID, "u1"), id="truncate"),
        pytest.param(lambda: ChatService.rewind_to_message(CHAT_ID, "u1"), id="rewind"),
    ],
)
async def test_s3_a_change_to_an_empty_conversation_removes_the_file(
    policy_db: PolicyDb, workspace: str, change: HistoryChange
) -> None:
    created = _plan(1, ("1", TodoStatus.IN_PROGRESS))
    await _seed(policy_db, [_message("u1", "user", 0), _message("a1", "assistant", 1, plan=created)])
    write_todos_sync_to_workspace(workspace, created, CHAT_ID)

    await change()

    assert not todos_path(workspace, CHAT_ID).is_file()


@pytest.mark.parametrize("change", SECOND_TURN_REMOVED)
async def test_s4_a_chat_that_never_had_a_plan_gets_no_file(policy_db: PolicyDb, workspace: str, change: HistoryChange) -> None:
    await _seed(policy_db, _two_turns(None, None))

    await change()

    assert not todos_path(workspace, CHAT_ID).is_file()


@pytest.mark.parametrize("change", SECOND_TURN_REMOVED)
async def test_s5_a_list_only_the_file_has_survives_the_change(
    policy_db: PolicyDb, workspace: str, change: HistoryChange
) -> None:
    # IM and scheduled turns save no plan with their messages, so the branch holds none before or after the change.
    only_in_the_file = _plan(3, ("1", TodoStatus.COMPLETED), ("2", TodoStatus.IN_PROGRESS))
    await _seed(policy_db, _two_turns(None, None))
    write_todos_sync_to_workspace(workspace, only_in_the_file, CHAT_ID)

    await change()

    assert _shape(_on_disk(workspace)) == (3, [("1", TodoStatus.COMPLETED), ("2", TodoStatus.IN_PROGRESS)])


def _sibling_turn(plan_on_a: TodoStore | None, plan_on_b: TodoStore | None, *, active: str) -> list[MessageDTO]:
    """One user message answered twice: ``a`` and ``b`` are the versions of the answer, ``active`` is the one shown."""
    return [
        _message("u1", "user", 0),
        _message("a", "assistant", 1, plan=plan_on_a, sibling_group_id="group", is_active=active == "a"),
        _message("b", "assistant", 2, plan=plan_on_b, sibling_group_id="group", is_active=active == "b"),
    ]


async def test_switching_to_a_sibling_without_the_plan_removes_it_from_the_file(policy_db: PolicyDb, workspace: str) -> None:
    shown = _plan(1, ("1", TodoStatus.IN_PROGRESS))
    await _seed(policy_db, _sibling_turn(shown, None, active="a"))
    write_todos_sync_to_workspace(workspace, shown, CHAT_ID)

    assert await ChatService.switch_sibling(CHAT_ID, "group", "b") is True

    assert not todos_path(workspace, CHAT_ID).is_file()


async def test_switching_to_a_sibling_with_a_plan_writes_it_to_the_file(policy_db: PolicyDb, workspace: str) -> None:
    other = _plan(1, ("1", TodoStatus.IN_PROGRESS))
    await _seed(policy_db, _sibling_turn(other, None, active="b"))

    assert await ChatService.switch_sibling(CHAT_ID, "group", "a") is True

    assert _shape(_on_disk(workspace)) == (1, [("1", TodoStatus.IN_PROGRESS)])
