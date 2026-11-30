"""TaskCliSessionStore against the real kanban task table: durable home of an external agent's CLI session ids per task."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from myrm_agent_harness.toolkits.acp.types import CliSessionRecord
from myrm_agent_harness.toolkits.kanban.types import KanbanBoard, KanbanTask
from sqlalchemy import select, update

from app.core.kanban.adapters.sqlalchemy_store import SqlAlchemyKanbanStore
from app.database.models.kanban import KanbanTaskModel
from app.platform_utils import get_session_factory
from app.services.external_agents.cli_session_store import ChatCliSessionStore, TaskCliSessionStore

_LONG_AGO = datetime(2026, 1, 1, tzinfo=UTC)


@pytest_asyncio.fixture
async def board_id() -> AsyncIterator[str]:
    store = SqlAlchemyKanbanStore()
    board = await store.save_board(KanbanBoard(board_id=f"board-{uuid.uuid4().hex}", name="CLI sessions"))
    yield board.board_id
    await store.delete_board(board.board_id)


async def _create_task(board_id: str) -> str:
    task = await SqlAlchemyKanbanStore().save_task(
        KanbanTask(task_id=f"task-{uuid.uuid4().hex[:10]}", board_id=board_id, title="Fix it", external_agent="claude")
    )
    async with get_session_factory()() as db:
        await db.execute(update(KanbanTaskModel).where(KanbanTaskModel.id == task.task_id).values(updated_at=_LONG_AGO))
        await db.commit()
    return task.task_id


async def _stored_column(task_id: str) -> dict[str, dict[str, str]] | None:
    async with get_session_factory()() as db:
        return (await db.execute(select(KanbanTaskModel.external_cli_sessions).where(KanbanTaskModel.id == task_id))).scalar_one()


async def _updated_at(task_id: str) -> datetime:
    async with get_session_factory()() as db:
        return (await db.execute(select(KanbanTaskModel.updated_at).where(KanbanTaskModel.id == task_id))).scalar_one()


async def test_a_new_store_instance_loads_what_a_previous_one_saved(board_id: str) -> None:
    """The server restarted: the store of the next process is a new object over the same task row."""
    task_id = await _create_task(board_id)
    record = CliSessionRecord("cli-abc", "/work/project")

    await TaskCliSessionStore(task_id).save("claude-task", record)

    assert await TaskCliSessionStore(task_id).load("claude-task") == record


async def test_saving_again_replaces_the_session_of_that_name_only(board_id: str) -> None:
    task_id = await _create_task(board_id)
    store = TaskCliSessionStore(task_id)
    await store.save("claude-task", CliSessionRecord("cli-1", "/work"))
    await store.save("codex-task", CliSessionRecord("cli-x", "/work"))

    await store.save("claude-task", CliSessionRecord("cli-2", "/other"))

    assert await store.load("claude-task") == CliSessionRecord("cli-2", "/other")
    assert await store.load("codex-task") == CliSessionRecord("cli-x", "/work")


async def test_every_task_keeps_its_own_conversation(board_id: str) -> None:
    first, second = await _create_task(board_id), await _create_task(board_id)

    await TaskCliSessionStore(first).save("claude-task", CliSessionRecord("cli-1", "/work"))

    assert await TaskCliSessionStore(second).load("claude-task") is None


async def test_a_task_that_does_not_exist_stores_and_loads_nothing() -> None:
    store = TaskCliSessionStore(f"missing-{uuid.uuid4().hex[:10]}")

    await store.save("claude-task", CliSessionRecord("cli-1", "/work"))

    assert await store.load("claude-task") is None


async def test_saving_a_session_is_not_task_activity(board_id: str) -> None:
    """Boards order by ``updated_at``; bookkeeping must not float a task to the top."""
    task_id = await _create_task(board_id)

    await TaskCliSessionStore(task_id).save("claude-task", CliSessionRecord("cli-1", "/work"))

    assert (await _updated_at(task_id)).replace(tzinfo=UTC) == _LONG_AGO


async def test_saving_the_task_through_the_store_keeps_the_conversation(board_id: str) -> None:
    """The kanban store rewrites a task on every status change; the CLI session column is not part of the task it writes."""
    task_id = await _create_task(board_id)
    await TaskCliSessionStore(task_id).save("claude-task", CliSessionRecord("cli-1", "/work"))
    kanban = SqlAlchemyKanbanStore()
    task = await kanban.get_task(task_id)
    assert task is not None

    task.title = "Renamed"
    await kanban.save_task(task)

    assert await TaskCliSessionStore(task_id).load("claude-task") == CliSessionRecord("cli-1", "/work")


async def test_a_chat_and_a_task_do_not_share_a_home(board_id: str) -> None:
    task_id = await _create_task(board_id)

    await TaskCliSessionStore(task_id).save("claude-task", CliSessionRecord("cli-1", "/work"))

    assert await ChatCliSessionStore(task_id).load("claude-task") is None


@pytest.mark.parametrize(
    "entry",
    [
        {"cwd": "/work"},
        {"cli_session_id": "", "cwd": "/work"},
        {"cli_session_id": 7, "cwd": "/work"},
        {"cli_session_id": "cli-1", "cwd": None},
        "not-an-entry",
    ],
)
async def test_an_unreadable_stored_entry_loads_as_no_session(board_id: str, entry: object) -> None:
    task_id = await _create_task(board_id)
    async with get_session_factory()() as db:
        await db.execute(
            update(KanbanTaskModel).where(KanbanTaskModel.id == task_id).values(external_cli_sessions={"claude-task": entry})
        )
        await db.commit()

    assert await TaskCliSessionStore(task_id).load("claude-task") is None


async def test_concurrent_saves_of_different_sessions_both_survive(board_id: str) -> None:
    """Two backends of one task finishing together read-modify-write the same JSON column."""
    task_id = await _create_task(board_id)
    store = TaskCliSessionStore(task_id)

    await asyncio.gather(*(store.save(f"agent-{index}", CliSessionRecord(f"cli-{index}", "/work")) for index in range(5)))

    assert sorted(await _stored_column(task_id) or {}) == [f"agent-{index}" for index in range(5)]
