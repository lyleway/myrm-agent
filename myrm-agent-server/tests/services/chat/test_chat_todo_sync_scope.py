"""Chats of one project share its workspace directory; each keeps its own todo list there.

[INPUT]
- app.services.chat.chat_todo_sync::resolve_session_todo_store, sync_workspace_todos_for_active_branch
- myrm_agent_harness.agent.meta_tools.progress.storage (POS: per-chat todo lists in the workspace)
- tests.support.branch_plan::saved_extra_data, assistant_message (POS: messages that carry a plan the way a saved turn carries it)

[OUTPUT]
- Cases proving the sync follows the workspace a chat runs in and never touches another chat's list.
- Cases proving the plan a chat shows is its own list, and the plan archived on its branch only when it has no list or
  its workspace cannot be found.
- Cases proving a failure to read the database or the list is skipped over with a WARNING, not dropped silently.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from myrm_agent_harness.agent.meta_tools.progress.schemas import TodoItem, TodoStatus, TodoStore
from myrm_agent_harness.agent.meta_tools.progress.storage import (
    read_todos_sync_from_workspace,
    write_todos_sync_to_workspace,
)

from app.database.dto import MessageDTO
from app.services.chat.chat_todo_sync import resolve_session_todo_store, sync_workspace_todos_for_active_branch
from tests.support.branch_plan import assistant_message, saved_extra_data

_CHAT_A = "chat-a"
_CHAT_B = "chat-b"
_GET_ALL_MESSAGES = "app.services.chat.chat_service.ChatService.get_all_messages"
_GET_CHAT_METADATA = "app.services.chat.chat_service.ChatService.get_chat_metadata"
_SYNC_LOGGER = "app.services.chat.chat_todo_sync"
_READ_TODOS = f"{_SYNC_LOGGER}.read_todos_sync_from_workspace"
_LOCKED = "database is locked"


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    """What the sync logged at WARNING or above: the level an operator sees in production."""
    return [r.getMessage() for r in caplog.records if r.name == _SYNC_LOGGER and r.levelno >= logging.WARNING]


def _list(goal: str, step_id: str, status: TodoStatus = TodoStatus.PENDING) -> TodoStore:
    return TodoStore(goal=goal, todos=[TodoItem(id=step_id, content=f"{goal} step", status=status)], revision=1)


def _message_with(chat_id: str, store: TodoStore) -> MessageDTO:
    return assistant_message(chat_id, extra_data=saved_extra_data(store), message_id=f"msg-{chat_id}")


@pytest.fixture
def project_workspace(tmp_path: Path) -> Iterator[str]:
    """Every chat of this project runs in the project's own directory, not in a sandbox of its own."""
    root = tmp_path / "project"
    root.mkdir()
    chat = SimpleNamespace(project_id="project-1", workspace_dir=None)
    project = SimpleNamespace(workspace_path=str(root))
    with (
        patch(_GET_CHAT_METADATA, new=AsyncMock(return_value=chat)),
        patch("app.services.project.project_service.ProjectService.get_project", new=AsyncMock(return_value=project)),
    ):
        yield str(root)


@pytest.mark.asyncio
async def test_a_rewind_realigns_the_list_in_the_workspace_the_chat_runs_in(project_workspace: str) -> None:
    write_todos_sync_to_workspace(project_workspace, _list("Later plan", "late", TodoStatus.COMPLETED), _CHAT_A)
    earlier = _list("Earlier plan", "early")

    with patch(_GET_ALL_MESSAGES, new=AsyncMock(return_value=[_message_with(_CHAT_A, earlier)])):
        await sync_workspace_todos_for_active_branch(_CHAT_A, had_branch_plan=True)

    synced = read_todos_sync_from_workspace(project_workspace, _CHAT_A)
    assert synced is not None
    assert [item.id for item in synced.todos] == ["early"]


@pytest.mark.asyncio
async def test_a_rewind_to_the_start_leaves_other_chats_lists_alone(project_workspace: str) -> None:
    write_todos_sync_to_workspace(project_workspace, _list("A's plan", "a1"), _CHAT_A)
    write_todos_sync_to_workspace(project_workspace, _list("B's plan", "b1"), _CHAT_B)

    with patch(_GET_ALL_MESSAGES, new=AsyncMock(return_value=[])):
        await sync_workspace_todos_for_active_branch(_CHAT_A, had_branch_plan=True)

    assert read_todos_sync_from_workspace(project_workspace, _CHAT_A) is None
    kept = read_todos_sync_from_workspace(project_workspace, _CHAT_B)
    assert kept is not None and kept.goal == "B's plan"


@pytest.mark.asyncio
async def test_a_session_key_names_the_same_list_as_the_chat_id(project_workspace: str) -> None:
    write_todos_sync_to_workspace(project_workspace, _list("Later plan", "late"), _CHAT_A)

    with patch(_GET_ALL_MESSAGES, new=AsyncMock(return_value=[_message_with(_CHAT_A, _list("Earlier", "early"))])):
        await sync_workspace_todos_for_active_branch(f"chat_{_CHAT_A}", had_branch_plan=True)

    synced = read_todos_sync_from_workspace(project_workspace, _CHAT_A)
    assert synced is not None
    assert [item.id for item in synced.todos] == ["early"]


@pytest.mark.asyncio
async def test_the_plan_is_read_from_the_chats_own_list(project_workspace: str) -> None:
    write_todos_sync_to_workspace(project_workspace, _list("A's plan", "a1"), _CHAT_A)
    write_todos_sync_to_workspace(project_workspace, _list("B's plan", "b1"), _CHAT_B)

    with patch(_GET_ALL_MESSAGES, new=AsyncMock(return_value=[])):
        first = await resolve_session_todo_store(_CHAT_A)
        second = await resolve_session_todo_store(_CHAT_B)
        neither = await resolve_session_todo_store("chat-c")

    assert first is not None and first.goal == "A's plan"
    assert second is not None and second.goal == "B's plan"
    assert neither is None


@pytest.mark.asyncio
async def test_a_failure_finding_the_workspace_skips_the_sync_and_is_warned_about(
    project_workspace: str, caplog: pytest.LogCaptureFixture
) -> None:
    write_todos_sync_to_workspace(project_workspace, _list("Later plan", "late"), _CHAT_A)

    with (
        patch(_GET_CHAT_METADATA, new=AsyncMock(side_effect=sqlite3.OperationalError(_LOCKED))),
        patch(_GET_ALL_MESSAGES, new=AsyncMock(return_value=[])),
        caplog.at_level(logging.WARNING, logger=_SYNC_LOGGER),
    ):
        await sync_workspace_todos_for_active_branch(_CHAT_A, had_branch_plan=True)

    kept = read_todos_sync_from_workspace(project_workspace, _CHAT_A)
    assert kept is not None and kept.goal == "Later plan"
    assert _warnings(caplog) == [f"Failed to resolve workspace root for chat {_CHAT_A}: {_LOCKED}"]


@pytest.mark.asyncio
async def test_a_chat_with_a_list_is_answered_without_reading_its_messages(project_workspace: str) -> None:
    write_todos_sync_to_workspace(project_workspace, _list("A's plan", "a1"), _CHAT_A)
    get_all_messages = AsyncMock(return_value=[])

    with patch(_GET_ALL_MESSAGES, new=get_all_messages):
        store = await resolve_session_todo_store(_CHAT_A)

    assert store is not None and store.goal == "A's plan"
    get_all_messages.assert_not_awaited()


@pytest.mark.asyncio
async def test_the_list_wins_over_the_plan_archived_with_the_messages(project_workspace: str) -> None:
    newer = _list("Newer plan", "new", TodoStatus.IN_PROGRESS)
    write_todos_sync_to_workspace(project_workspace, newer, _CHAT_A)

    with patch(_GET_ALL_MESSAGES, new=AsyncMock(return_value=[_message_with(_CHAT_A, _list("Older plan", "old"))])):
        store = await resolve_session_todo_store(_CHAT_A)

    assert store is not None and store.goal == "Newer plan"


@pytest.mark.asyncio
@pytest.mark.usefixtures("project_workspace")
async def test_a_chat_without_a_list_shows_the_plan_of_its_branch() -> None:
    with patch(_GET_ALL_MESSAGES, new=AsyncMock(return_value=[_message_with(_CHAT_A, _list("Branch plan", "b1"))])):
        store = await resolve_session_todo_store(_CHAT_A)

    assert store is not None and store.goal == "Branch plan"


@pytest.mark.asyncio
@pytest.mark.usefixtures("project_workspace")
async def test_a_failure_reading_the_branch_is_warned_about_and_no_plan_is_served(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (
        patch(_GET_ALL_MESSAGES, new=AsyncMock(side_effect=sqlite3.OperationalError(_LOCKED))),
        caplog.at_level(logging.WARNING, logger=_SYNC_LOGGER),
    ):
        store = await resolve_session_todo_store(_CHAT_A)

    assert store is None
    assert _warnings(caplog) == [f"Failed to fold todo state from conversation branch {_CHAT_A}: {_LOCKED}"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("project_workspace")
async def test_an_unreadable_list_is_warned_about_and_the_plan_of_the_branch_answers(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (
        patch(_GET_ALL_MESSAGES, new=AsyncMock(return_value=[_message_with(_CHAT_A, _list("Branch plan", "b1"))])),
        patch(_READ_TODOS, side_effect=PermissionError("denied")),
        caplog.at_level(logging.WARNING, logger=_SYNC_LOGGER),
    ):
        store = await resolve_session_todo_store(_CHAT_A)

    assert store is not None and store.goal == "Branch plan"
    assert _warnings(caplog) == [f"Failed to read workspace todos for session {_CHAT_A}: denied"]


@pytest.mark.asyncio
async def test_a_chat_whose_workspace_cannot_be_found_shows_the_plan_of_its_branch() -> None:
    with (
        patch(f"{_SYNC_LOGGER}.find_chat_workspace_root", new=AsyncMock(return_value=None)),
        patch(_READ_TODOS) as read_todos,
        patch(_GET_ALL_MESSAGES, new=AsyncMock(return_value=[_message_with(_CHAT_A, _list("Branch plan", "b1"))])),
    ):
        store = await resolve_session_todo_store(_CHAT_A)

    assert store is not None and store.goal == "Branch plan"
    read_todos.assert_not_called()


@pytest.mark.asyncio
async def test_a_failure_reading_the_messages_skips_the_sync_and_is_warned_about(
    project_workspace: str, caplog: pytest.LogCaptureFixture
) -> None:
    write_todos_sync_to_workspace(project_workspace, _list("Later plan", "late"), _CHAT_A)

    with (
        patch(_GET_ALL_MESSAGES, new=AsyncMock(side_effect=sqlite3.OperationalError(_LOCKED))),
        caplog.at_level(logging.WARNING, logger=_SYNC_LOGGER),
    ):
        await sync_workspace_todos_for_active_branch(_CHAT_A, had_branch_plan=True)

    kept = read_todos_sync_from_workspace(project_workspace, _CHAT_A)
    assert kept is not None and kept.goal == "Later plan"
    assert _warnings(caplog) == [f"Failed to sync workspace todos for active branch on chat {_CHAT_A}: {_LOCKED}"]
