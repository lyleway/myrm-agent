"""Strict `completion_criteria` validation on the task create/update writer paths.

[INPUT]
- app.services.kanban.task_ops::add_task, update_task (POS: task writers under test)
- app.core.kanban.adapters.sqlalchemy_store::SqlAlchemyKanbanStore (POS: real persistence)

[OUTPUT]
Pins the three-way distinction between omitted (UNSET), explicit null clear, and explicit empty/invalid values
([]/blank/mixed bad items), plus the ban on overriding completion_criteria through metadata/metadata_patch.

[POS]
tests/services/kanban/test_task_ops_completion_criteria.py
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
import pytest_asyncio
from myrm_agent_harness.toolkits.kanban.types import KanbanBoard, KanbanTask

from app.core.kanban.adapters.sqlalchemy_store import SqlAlchemyKanbanStore
from app.services.kanban.task_ops import add_task, update_task

_INVALID_VALUES: tuple[object, ...] = (
    [],
    "",
    "   \n\t ",
    [{"type": "unknown", "command": "echo hi"}],
    [{"type": "shell", "command": "  "}],
    [{"type": "semantic", "criteria": " "}],
    [{"type": "semantic", "criteria": "ok"}, {"type": "shell", "command": "ls", "timeout_seconds": "60"}],
    [{"type": "semantic", "criteria": "ok", "extra": True}],
    ["ok", "   "],
    42,
)


@dataclass(frozen=True)
class _Board:
    store: SqlAlchemyKanbanStore
    board_id: str

    async def add(self, **fields: object) -> KanbanTask:
        return await add_task(
            self.store,
            {},
            self.board_id,
            "Task",
            validate_agent_id=_never_validate,
            wake_dispatcher=lambda _board_id: None,
            **fields,
        )

    async def update(self, task_id: str, **fields: object) -> KanbanTask | None:
        return await update_task(
            self.store,
            task_id,
            validate_agent_id=_never_validate,
            **fields,
        )


async def _never_validate(_agent_id: str) -> None:
    return None


@pytest_asyncio.fixture
async def board() -> AsyncIterator[_Board]:
    store = SqlAlchemyKanbanStore()
    saved = await store.save_board(KanbanBoard(board_id=f"board-{uuid.uuid4().hex}", name="Criteria validation"))
    yield _Board(store, saved.board_id)
    await store.delete_board(saved.board_id)


@pytest.mark.asyncio
async def test_create_accepts_valid_string_and_structured_criteria(board: _Board) -> None:
    string_task = await board.add(completion_criteria="tests pass")
    structured = [{"type": "shell", "command": "test -f out.txt", "timeout_seconds": 10}]
    list_task = await board.add(completion_criteria=structured)

    assert string_task.metadata["completion_criteria"] == "tests pass"
    assert list_task.metadata["completion_criteria"] == structured


@pytest.mark.asyncio
async def test_create_omitted_and_explicit_null_are_unconfigured(board: _Board) -> None:
    omitted = await board.add()
    explicit_null = await board.add(completion_criteria=None)

    assert "completion_criteria" not in omitted.metadata
    assert "completion_criteria" not in explicit_null.metadata


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_value", _INVALID_VALUES)
async def test_create_rejects_explicit_empty_or_mixed_invalid_criteria(board: _Board, bad_value: object) -> None:
    with pytest.raises(ValueError):
        await board.add(completion_criteria=bad_value)

    assert await board.store.list_tasks(board.board_id) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("patch", [{"completion_criteria": "override"}, {"completion_criteria": None}])
async def test_create_rejects_metadata_patch_criteria_override(board: _Board, patch: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="metadata_patch"):
        await board.add(completion_criteria="real criteria", metadata_patch=patch)

    assert await board.store.list_tasks(board.board_id) == []


@pytest.mark.asyncio
async def test_update_omitted_is_unset_while_explicit_null_clears(board: _Board) -> None:
    task = await board.add(completion_criteria="original")

    renamed = await board.update(task.task_id, title="Renamed")
    assert renamed is not None
    assert renamed.title == "Renamed"
    assert renamed.metadata["completion_criteria"] == "original"

    cleared = await board.update(task.task_id, completion_criteria=None)
    assert cleared is not None
    assert "completion_criteria" not in cleared.metadata


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_value", _INVALID_VALUES)
async def test_update_rejects_explicit_empty_or_mixed_invalid_criteria_and_keeps_old(
    board: _Board, bad_value: object
) -> None:
    task = await board.add(completion_criteria="original")

    with pytest.raises(ValueError):
        await board.update(task.task_id, completion_criteria=bad_value)

    stored = await board.store.get_task(task.task_id)
    assert stored is not None
    assert stored.metadata["completion_criteria"] == "original"


@pytest.mark.asyncio
@pytest.mark.parametrize("patch", [{"completion_criteria": "override"}, {"completion_criteria": None}])
async def test_update_rejects_metadata_criteria_override_and_keeps_old(
    board: _Board, patch: dict[str, object]
) -> None:
    task = await board.add(completion_criteria="original")

    with pytest.raises(ValueError, match="metadata"):
        await board.update(task.task_id, metadata=patch)

    stored = await board.store.get_task(task.task_id)
    assert stored is not None
    assert stored.metadata["completion_criteria"] == "original"


@pytest.mark.asyncio
async def test_update_allows_unrelated_metadata_without_touching_criteria(board: _Board) -> None:
    task = await board.add(completion_criteria="original")

    updated = await board.update(task.task_id, metadata={"extra": "data"})

    assert updated is not None
    assert updated.metadata["completion_criteria"] == "original"
    assert updated.metadata["extra"] == "data"
