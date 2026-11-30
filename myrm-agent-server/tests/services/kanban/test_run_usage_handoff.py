"""A run's token usage and cost reach the run record through the real SQL store.

[INPUT]
- myrm_agent_harness KanbanDispatcher over app.core.kanban.adapters::SqlAlchemyKanbanStore (POS: the store hands out a fresh task on every read, which is what the dispatcher closes a run on)
- app.services.kanban.task_runner.usage::record_run_usage (POS: leaves a run's usage on the stored task)
- app.services.kanban.task_runner::KanbanTaskRunner + tests.support.kanban_real_agent_run (POS: the production worker run, with only the agent's inputs and its event stream replaced)

[OUTPUT]
Pins that usage recorded while a run ends lands on that run and nowhere else, that the usage a worker's stream reports
reaches its run record through the production runner, that a run without usage does not inherit an earlier run's,
that recording touches the stored task only when something changes, and that a store that fails while recording costs
the figures only, never the run that has finished.

[POS]
tests/services/kanban/test_run_usage_handoff.py
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from myrm_agent_harness.toolkits.kanban.dispatcher import KanbanDispatcher
from myrm_agent_harness.toolkits.kanban.protocols import TaskRunner
from myrm_agent_harness.toolkits.kanban.types import (
    KANBAN_COMPLETION_INTENT_KEY,
    BoardSettings,
    KanbanBoard,
    KanbanTask,
    TaskRun,
    TaskStatus,
)

from app.core.kanban.adapters.sqlalchemy_store import SqlAlchemyKanbanStore
from app.services.kanban.task_runner import KanbanTaskRunner
from app.services.kanban.task_runner.usage import record_run_usage
from tests.support.kanban_real_agent_run import real_agent_run

WAIT_SECONDS = 20
USAGE = {"input_tokens": 11, "output_tokens": 5}


@pytest_asyncio.fixture
async def store() -> AsyncIterator[SqlAlchemyKanbanStore]:
    yield SqlAlchemyKanbanStore()


@pytest_asyncio.fixture
async def board(store: SqlAlchemyKanbanStore) -> AsyncIterator[KanbanBoard]:
    saved = await store.save_board(
        KanbanBoard(
            board_id=f"board-{uuid.uuid4().hex}",
            name="Usage handoff",
            settings=BoardSettings(max_concurrent_tasks=2, heartbeat_interval_seconds=1, zombie_timeout_seconds=60),
        )
    )
    yield saved
    await store.delete_board(saved.board_id)


async def _ready_task(store: SqlAlchemyKanbanStore, board: KanbanBoard) -> KanbanTask:
    return await store.save_task(
        KanbanTask(task_id=f"task-{uuid.uuid4().hex[:8]}", board_id=board.board_id, title="Usage", status=TaskStatus.READY)
    )


class _Runner:
    """Ends a run the way the agent run does: usage goes onto the stored task, then the run reports success."""

    def __init__(self, store: SqlAlchemyKanbanStore, usage: dict[str, int] | None, cost_usd: float | None) -> None:
        self._store = store
        self._usage = usage
        self._cost_usd = cost_usd

    async def run(self, task: KanbanTask) -> tuple[bool, str]:
        fresh = await self._store.get_task(task.task_id)
        assert fresh is not None
        fresh.metadata = {**fresh.metadata, KANBAN_COMPLETION_INTENT_KEY: True}
        fresh.result = "done"
        await self._store.save_task(fresh)
        await record_run_usage(self._store, task.task_id, usage=self._usage, cost_usd=self._cost_usd)
        return True, "done"


async def _run_once(store: SqlAlchemyKanbanStore, board: KanbanBoard, runner: TaskRunner, task: KanbanTask) -> TaskRun:
    dispatcher = KanbanDispatcher(store, runner, board)
    await dispatcher.start()
    try:

        async def finished() -> TaskRun:
            while not (runs := [run for run in await store.list_runs(task.task_id) if run.ended_at is not None]):
                await asyncio.sleep(0.02)
            return runs[-1]

        return await asyncio.wait_for(finished(), timeout=WAIT_SECONDS)
    finally:
        await dispatcher.stop()


@pytest.mark.asyncio
async def test_usage_left_on_the_stored_task_lands_on_the_run_and_leaves_the_task(
    store: SqlAlchemyKanbanStore, board: KanbanBoard
) -> None:
    task = await _ready_task(store, board)

    run = await _run_once(store, board, _Runner(store, USAGE, 0.5), task)

    assert (run.token_usage, run.cost_usd) == (USAGE, 0.5)
    closed = await store.get_task(task.task_id)
    assert closed is not None
    assert "last_token_usage" not in closed.metadata
    assert "last_cost_usd" not in closed.metadata


@pytest.mark.asyncio
async def test_the_usage_a_worker_stream_reports_reaches_its_run_through_the_production_runner(
    store: SqlAlchemyKanbanStore, board: KanbanBoard
) -> None:
    task = await _ready_task(store, board)

    async def stream(*_args: object, **_kwargs: object) -> AsyncIterator[dict[str, object]]:
        # The worker completes its task from inside the stream, which is when its kanban_complete tool writes the store.
        fresh = await store.get_task(task.task_id)
        assert fresh is not None
        fresh.metadata = {**fresh.metadata, KANBAN_COMPLETION_INTENT_KEY: True}
        fresh.result = "done"
        await store.save_task(fresh)
        yield {"type": "message", "data": "done"}
        yield {"type": "message_end", "usage": USAGE, "cost_usd": 0.5}

    runner = KanbanTaskRunner(store)
    with real_agent_run(runner, stream):
        run = await _run_once(store, board, runner, task)

    assert (run.token_usage, run.cost_usd) == (USAGE, 0.5)


@pytest.mark.asyncio
async def test_a_run_without_usage_does_not_inherit_what_an_earlier_run_left(
    store: SqlAlchemyKanbanStore, board: KanbanBoard
) -> None:
    task = await _ready_task(store, board)
    await record_run_usage(store, task.task_id, usage=USAGE, cost_usd=0.5)

    run = await _run_once(store, board, _Runner(store, None, None), task)

    assert (run.token_usage, run.cost_usd) == (None, None)


@pytest.mark.asyncio
async def test_recording_for_a_task_that_is_gone_is_a_noop(store: SqlAlchemyKanbanStore) -> None:
    await record_run_usage(store, f"gone-{uuid.uuid4().hex}", usage=USAGE, cost_usd=0.5)


@pytest.mark.asyncio
async def test_the_stored_task_is_rewritten_only_when_the_recorded_usage_changes(
    store: SqlAlchemyKanbanStore, board: KanbanBoard
) -> None:
    task = await _ready_task(store, board)
    await record_run_usage(store, task.task_id, usage=USAGE, cost_usd=0.5)

    with patch.object(store, "save_task", wraps=store.save_task) as save:
        await record_run_usage(store, task.task_id, usage=USAGE, cost_usd=0.5)
        save.assert_not_awaited()

        await record_run_usage(store, task.task_id, usage={"input_tokens": 1}, cost_usd=0.5)
        assert save.await_count == 1

        await record_run_usage(store, task.task_id, usage={}, cost_usd=None)
        assert save.await_count == 2

        await record_run_usage(store, task.task_id, usage=None, cost_usd=None)
        assert save.await_count == 2

    stored = await store.get_task(task.task_id)
    assert stored is not None
    assert "last_token_usage" not in stored.metadata
    assert "last_cost_usd" not in stored.metadata


@pytest.mark.asyncio
@pytest.mark.parametrize("failing", ["get_task", "save_task"])
async def test_a_store_that_fails_while_recording_costs_the_figures_not_the_run(
    store: SqlAlchemyKanbanStore, board: KanbanBoard, failing: str, caplog: pytest.LogCaptureFixture
) -> None:
    task = await _ready_task(store, board)

    with (
        patch.object(store, failing, new=AsyncMock(side_effect=RuntimeError("database is locked"))),
        caplog.at_level(logging.WARNING, logger="app.services.kanban.task_runner.usage"),
    ):
        await record_run_usage(store, task.task_id, usage=USAGE, cost_usd=0.5)

    assert "Could not record the usage of a run" in caplog.text
    assert task.task_id[:8] in caplog.text
