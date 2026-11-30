"""What a run used reaches its run record through the stored task.

The dispatcher closes a run on the task it reads back from the store, so usage a runner sets on the object it was
handed never arrives; a runner leaves it on the stored task, under the keys the dispatcher takes it from.
"""

from __future__ import annotations

import asyncio
import copy

import pytest

from myrm_agent_harness.toolkits.kanban.dispatcher import KanbanDispatcher
from myrm_agent_harness.toolkits.kanban.stores import InMemoryKanbanStore
from myrm_agent_harness.toolkits.kanban.types import (
    KANBAN_RUN_COST_USD_KEY,
    KANBAN_RUN_TOKEN_USAGE_KEY,
    BoardSettings,
    KanbanBoard,
    KanbanTask,
    TaskPriority,
    TaskStatus,
    take_run_usage,
)


class _CopyingStore(InMemoryKanbanStore):
    """A store that hands out copies, as a database does: a task a caller mutates is not the stored one."""

    async def get_task(self, task_id: str) -> KanbanTask | None:
        task = await super().get_task(task_id)
        return copy.deepcopy(task) if task is not None else None

    async def save_task(self, task: KanbanTask) -> KanbanTask:
        return await super().save_task(copy.deepcopy(task))

    async def list_ready_tasks(self, board_id: str) -> list[KanbanTask]:
        return [copy.deepcopy(task) for task in await super().list_ready_tasks(board_id)]


def _board() -> KanbanBoard:
    return KanbanBoard(
        board_id="b1",
        name="Board",
        settings=BoardSettings(max_concurrent_tasks=2, heartbeat_interval_seconds=1, zombie_timeout_seconds=60),
    )


def _ready(task_id: str) -> KanbanTask:
    return KanbanTask(
        task_id=task_id, board_id="b1", title=task_id, status=TaskStatus.READY, priority=TaskPriority.NORMAL
    )


def test_take_run_usage_removes_what_the_run_left_and_returns_it() -> None:
    metadata: dict[str, object] = {
        KANBAN_RUN_TOKEN_USAGE_KEY: {"input_tokens": 11, "output_tokens": 5},
        KANBAN_RUN_COST_USD_KEY: 0.5,
        "kept": 1,
    }

    assert take_run_usage(metadata) == ({"input_tokens": 11, "output_tokens": 5}, 0.5)
    assert metadata == {"kept": 1}


@pytest.mark.parametrize(
    "metadata",
    [
        None,
        {},
        {KANBAN_RUN_TOKEN_USAGE_KEY: "many", KANBAN_RUN_COST_USD_KEY: "free"},
        {KANBAN_RUN_TOKEN_USAGE_KEY: None, KANBAN_RUN_COST_USD_KEY: True},
    ],
)
def test_take_run_usage_reports_nothing_for_what_is_not_usage(metadata: dict[str, object] | None) -> None:
    assert take_run_usage(metadata) == (None, None)


class _UsageRunner:
    """Leaves its usage the way a host must: on the stored task, as the run ends."""

    def __init__(self, store: InMemoryKanbanStore) -> None:
        self._store = store

    async def run(self, task: KanbanTask) -> tuple[bool, str]:
        stored = await self._store.get_task(task.task_id)
        assert stored is not None
        stored.metadata[KANBAN_RUN_TOKEN_USAGE_KEY] = {"input_tokens": 11, "output_tokens": 5}
        stored.metadata[KANBAN_RUN_COST_USD_KEY] = 0.5
        await self._store.save_task(stored)
        return True, "done"


@pytest.mark.asyncio
async def test_usage_left_on_the_stored_task_lands_on_the_run_and_is_taken_off_the_task() -> None:
    store = _CopyingStore()
    board = _board()
    await store.save_board(board)
    await store.save_task(_ready("t1"))

    dispatcher = KanbanDispatcher(store, _UsageRunner(store), board)
    await dispatcher.start()
    for _ in range(100):
        task = await store.get_task("t1")
        if task is not None and task.status == TaskStatus.COMPLETED:
            break
        await asyncio.sleep(0.02)
    await dispatcher.stop()

    runs = await store.list_runs("t1")
    assert [(run.token_usage, run.cost_usd) for run in runs] == [({"input_tokens": 11, "output_tokens": 5}, 0.5)]
    task = await store.get_task("t1")
    assert task is not None
    assert KANBAN_RUN_TOKEN_USAGE_KEY not in task.metadata
    assert KANBAN_RUN_COST_USD_KEY not in task.metadata
