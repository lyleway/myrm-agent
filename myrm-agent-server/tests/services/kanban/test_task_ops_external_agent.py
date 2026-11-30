"""``task_ops`` is where every writer of a task passes: the pairing of ``external_agent`` with what shapes the worker is checked here.

[INPUT]
- app.services.kanban.task_ops::add_task, update_task (POS: the writers under test, over the real store)

[OUTPUT]
Pins the guard that the HTTP schema alone cannot give (internal callers: decompose, race, pipelines, the agent's own tools):
a name is 1 to 255 characters after trimming, it is never paired with an agent, a model override or goal mode, and the
pairing is judged on what the task will be after the update, whichever field the caller touched. What the agent may do
without asking is chosen when the task is made, needs an agent to apply to, is stored and read back, and starts over at
``safe`` once the task is handed to another agent or back to the worker.

[POS]
tests/services/kanban/test_task_ops_external_agent.py
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import TypedDict, Unpack
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from myrm_agent_harness.toolkits.kanban.types import ExternalPermissionMode, KanbanBoard, KanbanTask

from app.core.kanban.adapters.sqlalchemy_store import SqlAlchemyKanbanStore
from app.services.kanban.task_ops import add_task, update_task


class _EditWorker(TypedDict, total=False):
    """What shapes the built-in worker, as an update may set it."""

    agent_id: str
    model_override: str


class _NewWorker(_EditWorker, total=False):
    """What shapes the built-in worker, as a new task may set it."""

    goal_mode: bool


class _NewTask(_NewWorker, total=False):
    external_agent: str | None
    external_permission_mode: ExternalPermissionMode


class _TaskEdit(_EditWorker, total=False):
    title: str
    external_agent: str | None


@dataclass(frozen=True)
class _Board:
    """A stored board and the writers of its tasks, as every caller of ``task_ops`` uses them."""

    store: SqlAlchemyKanbanStore
    board_id: str

    async def add(self, **fields: Unpack[_NewTask]) -> KanbanTask:
        return await add_task(
            self.store,
            {},
            self.board_id,
            "Fix it",
            validate_agent_id=AsyncMock(),
            wake_dispatcher=lambda _board_id: None,
            **fields,
        )

    async def update(self, task_id: str, **fields: Unpack[_TaskEdit]) -> KanbanTask | None:
        return await update_task(self.store, task_id, validate_agent_id=AsyncMock(), **fields)


@pytest_asyncio.fixture
async def board() -> AsyncIterator[_Board]:
    store = SqlAlchemyKanbanStore()
    saved = await store.save_board(KanbanBoard(board_id=f"board-{uuid.uuid4().hex}", name="Task ops"))
    yield _Board(store, saved.board_id)
    await store.delete_board(saved.board_id)


async def test_the_name_is_stored_trimmed(board: _Board) -> None:
    task = await board.add(external_agent="  claude  ")

    assert task.external_agent == "claude"


@pytest.mark.parametrize("name", ["", "   ", "a" * 256])
async def test_a_name_that_is_empty_or_longer_than_a_column_holds_is_refused(board: _Board, name: str) -> None:
    with pytest.raises(ValueError, match="1 to 255 characters"):
        await board.add(external_agent=name)


@pytest.mark.parametrize(
    "worker",
    [{"agent_id": "writer"}, {"model_override": "anthropic/claude-sonnet-4"}, {"goal_mode": True}],
    ids=["agent", "model", "goal"],
)
async def test_a_new_task_cannot_pair_the_agent_with_what_shapes_the_worker(board: _Board, worker: _NewWorker) -> None:
    with pytest.raises(ValueError, match="cannot be combined"):
        await board.add(external_agent="claude", **worker)


@pytest.mark.parametrize(
    "worker", [{"agent_id": "writer"}, {"model_override": "anthropic/claude-sonnet-4"}], ids=["agent", "model"]
)
async def test_a_worker_setting_cannot_be_added_to_a_task_on_an_external_agent(board: _Board, worker: _EditWorker) -> None:
    task = await board.add(external_agent="claude")

    with pytest.raises(ValueError, match="cannot be combined"):
        await board.update(task.task_id, **worker)

    stored = await board.store.get_task(task.task_id)
    assert stored is not None
    assert (stored.agent_id, stored.model_override, stored.external_agent) == (None, None, "claude")


async def test_the_agent_cannot_be_added_to_a_task_that_has_a_worker_setting(board: _Board) -> None:
    task = await board.add(agent_id="writer")

    with pytest.raises(ValueError, match="cannot be combined"):
        await board.update(task.task_id, external_agent="claude")


async def test_switching_executor_in_one_update_is_allowed(board: _Board) -> None:
    task = await board.add(external_agent="claude")

    switched = await board.update(
        task.task_id, agent_id="writer", model_override="anthropic/claude-sonnet-4", external_agent=None
    )

    assert switched is not None
    assert (switched.agent_id, switched.model_override, switched.external_agent) == (
        "writer",
        "anthropic/claude-sonnet-4",
        None,
    )


async def _with_failures(board: _Board, task: KanbanTask) -> None:
    task.consecutive_failures = 2
    task.error = "The external agent isn't available here"
    await board.store.save_task(task)


async def test_an_update_that_leaves_the_agent_alone_keeps_it_and_the_failures(board: _Board) -> None:
    task = await board.add(external_agent="claude")
    await _with_failures(board, task)

    renamed = await board.update(task.task_id, title="Renamed")

    assert renamed is not None
    assert (renamed.external_agent, renamed.consecutive_failures, renamed.error) == (
        "claude",
        2,
        "The external agent isn't available here",
    )


async def test_naming_the_same_agent_again_is_not_a_change_so_its_failures_stay(board: _Board) -> None:
    task = await board.add(external_agent="claude")
    await _with_failures(board, task)

    same = await board.update(task.task_id, external_agent="claude")
    other = await board.update(task.task_id, external_agent="codex")

    assert same is not None
    assert other is not None
    assert (same.consecutive_failures, same.error) == (2, "The external agent isn't available here")
    assert (other.consecutive_failures, other.error) == (0, "")


async def test_updating_a_task_that_is_gone_is_none(board: _Board) -> None:
    assert await board.update(f"gone-{uuid.uuid4().hex}", external_agent="claude") is None


async def _stored(board: _Board, task: KanbanTask) -> KanbanTask:
    stored = await board.store.get_task(task.task_id)
    assert stored is not None
    return stored


async def test_a_task_is_made_asking_first_unless_its_person_lets_the_agent_act(board: _Board) -> None:
    asking = await board.add(external_agent="claude")
    acting = await board.add(external_agent="claude", external_permission_mode="allow_all")

    assert (await _stored(board, asking)).external_permission_mode == "safe"
    assert (await _stored(board, acting)).external_permission_mode == "allow_all"


async def test_letting_an_agent_act_unasked_needs_an_agent_to_let(board: _Board) -> None:
    with pytest.raises(ValueError, match="needs an external_agent"):
        await board.add(external_permission_mode="allow_all")


async def test_another_agent_starts_asking_again_and_so_does_the_worker(board: _Board) -> None:
    task = await board.add(external_agent="claude", external_permission_mode="allow_all")

    switched = await board.update(task.task_id, external_agent="codex")
    assert switched is not None
    assert (switched.external_agent, switched.external_permission_mode) == ("codex", "safe")

    task = await board.add(external_agent="claude", external_permission_mode="allow_all")
    handed_back = await board.update(task.task_id, external_agent=None)
    assert handed_back is not None
    assert (handed_back.external_agent, handed_back.external_permission_mode) == (None, "safe")
    assert (await _stored(board, task)).external_permission_mode == "safe"


async def test_naming_the_same_agent_again_or_editing_the_task_keeps_what_the_agent_may_do(board: _Board) -> None:
    task = await board.add(external_agent="claude", external_permission_mode="allow_all")

    await board.update(task.task_id, external_agent="claude")
    await board.update(task.task_id, title="Renamed")

    stored = await _stored(board, task)
    assert (stored.external_agent, stored.external_permission_mode) == ("claude", "allow_all")
