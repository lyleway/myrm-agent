"""``KanbanTask.external_agent`` against the real SQLite schema: stored, read back, listed, and kept through a plan revision."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest_asyncio
from myrm_agent_harness.toolkits.kanban.protocols import PlanRevisionSpec, TaskRevisionItem
from myrm_agent_harness.toolkits.kanban.types import KanbanBoard, KanbanTask, TaskStatus

from app.core.kanban.adapters.sqlalchemy_store import SqlAlchemyKanbanStore


def _task(board_id: str, **fields: object) -> KanbanTask:
    return KanbanTask(
        task_id=f"task-{uuid.uuid4().hex[:10]}",
        board_id=board_id,
        title="Fix it",
        status=TaskStatus.READY,
        **fields,  # type: ignore[arg-type]
    )


@pytest_asyncio.fixture
async def board_id() -> AsyncIterator[str]:
    store = SqlAlchemyKanbanStore()
    board = await store.save_board(KanbanBoard(board_id=f"board-{uuid.uuid4().hex}", name="External agent"))
    yield board.board_id
    await store.delete_board(board.board_id)


async def test_the_external_agent_of_a_task_is_stored_and_read_back(board_id: str) -> None:
    store = SqlAlchemyKanbanStore()
    saved = await store.save_task(_task(board_id, external_agent="claude"))

    loaded = await store.get_task(saved.task_id)

    assert loaded is not None
    assert loaded.external_agent == "claude"


async def test_a_task_without_one_reads_back_without_one(board_id: str) -> None:
    store = SqlAlchemyKanbanStore()
    saved = await store.save_task(_task(board_id))

    loaded = await store.get_task(saved.task_id)

    assert loaded is not None
    assert loaded.external_agent is None


async def test_the_external_agent_can_be_changed_and_cleared_on_a_stored_task(board_id: str) -> None:
    store = SqlAlchemyKanbanStore()
    saved = await store.save_task(_task(board_id, external_agent="claude"))

    saved.external_agent = "codex"
    await store.save_task(saved)
    changed = await store.get_task(saved.task_id)
    saved.external_agent = None
    await store.save_task(saved)
    cleared = await store.get_task(saved.task_id)

    assert changed is not None
    assert cleared is not None
    assert (changed.external_agent, cleared.external_agent) == ("codex", None)


async def test_a_board_lists_the_external_agent_of_each_task(board_id: str) -> None:
    store = SqlAlchemyKanbanStore()
    external = await store.save_task(_task(board_id, external_agent="claude"))
    worker = await store.save_task(_task(board_id, agent_id="writer"))

    listed = {task.task_id: task.external_agent for task in await store.list_tasks(board_id)}

    assert listed == {external.task_id: "claude", worker.task_id: None}


async def test_a_plan_revision_keeps_the_executor_of_a_task_on_an_external_agent(board_id: str) -> None:
    """The planner proposes Myrm agents and models; it does not know the user put this task on an external agent."""
    store = SqlAlchemyKanbanStore()
    external = await store.save_task(_task(board_id, external_agent="claude"))
    worker = await store.save_task(_task(board_id))

    outcome = await store.revise_plan(
        PlanRevisionSpec(
            board_id=board_id,
            task_changes=tuple(
                TaskRevisionItem(
                    action="update",
                    task_id=task.task_id,
                    title="Revised",
                    agent_id="writer",
                    model_override="anthropic/claude-sonnet-4",
                )
                for task in (external, worker)
            ),
        )
    )

    revised_external = await store.get_task(external.task_id)
    revised_worker = await store.get_task(worker.task_id)
    assert outcome.ok
    assert revised_external is not None
    assert revised_worker is not None
    assert (
        revised_external.title,
        revised_external.agent_id,
        revised_external.model_override,
        revised_external.external_agent,
    ) == (
        "Revised",
        None,
        None,
        "claude",
    )
    assert (revised_worker.agent_id, revised_worker.model_override) == ("writer", "anthropic/claude-sonnet-4")
