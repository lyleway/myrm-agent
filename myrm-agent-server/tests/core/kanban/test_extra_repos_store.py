"""``KanbanTask.extra_repos`` against the real SQLite schema: stored in order, read back, listed, replaced and cleared."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest_asyncio
from myrm_agent_harness.toolkits.kanban.types import KanbanBoard, KanbanTask, TaskStatus

from app.core.kanban.adapters.sqlalchemy_store import SqlAlchemyKanbanStore


def _task(board_id: str, **fields: object) -> KanbanTask:
    return KanbanTask(
        task_id=f"task-{uuid.uuid4().hex[:10]}",
        board_id=board_id,
        title="Change the contract",
        status=TaskStatus.READY,
        **fields,  # type: ignore[arg-type]
    )


@pytest_asyncio.fixture
async def board_id() -> AsyncIterator[str]:
    store = SqlAlchemyKanbanStore()
    board = await store.save_board(KanbanBoard(board_id=f"board-{uuid.uuid4().hex}", name="Extra repos"))
    yield board.board_id
    await store.delete_board(board.board_id)


async def test_the_further_repositories_of_a_task_are_stored_in_order_and_read_back(board_id: str) -> None:
    store = SqlAlchemyKanbanStore()
    saved = await store.save_task(_task(board_id, workspace_path="/work/api", extra_repos=["/work/web", "/work/docs"]))

    loaded = await store.get_task(saved.task_id)

    assert loaded is not None
    assert loaded.extra_repos == ["/work/web", "/work/docs"]
    assert loaded.workspace_path == "/work/api"


async def test_a_task_that_spans_none_reads_back_spanning_none(board_id: str) -> None:
    store = SqlAlchemyKanbanStore()
    saved = await store.save_task(_task(board_id))

    loaded = await store.get_task(saved.task_id)

    assert loaded is not None
    assert loaded.extra_repos == []


async def test_the_further_repositories_are_listed_with_the_board_tasks(board_id: str) -> None:
    store = SqlAlchemyKanbanStore()
    saved = await store.save_task(_task(board_id, workspace_path="/work/api", extra_repos=["/work/web"]))

    listed = {task.task_id: task for task in await store.list_tasks(board_id)}

    assert listed[saved.task_id].extra_repos == ["/work/web"]


async def test_the_further_repositories_follow_the_task_when_it_is_saved_again(board_id: str) -> None:
    store = SqlAlchemyKanbanStore()
    saved = await store.save_task(_task(board_id, workspace_path="/work/api", extra_repos=["/work/web"]))

    saved.extra_repos = ["/work/docs", "/work/infra"]
    await store.save_task(saved)
    replaced = await store.get_task(saved.task_id)
    saved.extra_repos = []
    await store.save_task(saved)
    cleared = await store.get_task(saved.task_id)

    assert replaced is not None
    assert replaced.extra_repos == ["/work/docs", "/work/infra"]
    assert cleared is not None
    assert cleared.extra_repos == []
