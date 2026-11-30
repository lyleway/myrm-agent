"""The two run-entry gates look at every repository of a task, not only its working folder.

[INPUT]
- app.services.kanban.task_runner.worktree.workdir_gate::hold_for_unusable_workdir (POS: run-entry gate on the working folders)
- app.services.kanban.task_runner.worktree.landing_gate::hold_for_unlanded_parents (POS: run-entry gate on parents' failed merges)
- myrm_agent_harness InMemoryKanbanStore

[OUTPUT]
Pins that a task is held when any one of its further repositories is a folder it may not work in; that a completed
parent whose merge failed holds a dependent when they share any repository, whichever of the two lists it is in; and
that a parent sharing none never holds it.

[POS]
tests/services/kanban/test_multi_repo_gates.py
"""

from __future__ import annotations

from pathlib import Path

import pytest
from myrm_agent_harness.toolkits.kanban.stores import InMemoryKanbanStore
from myrm_agent_harness.toolkits.kanban.types import BlockKind, KanbanBoard, KanbanTask, TaskEventKind, TaskStatus

from app.services.kanban.task_runner.worktree.landing_gate import PARENT_MERGE_FAILED_REASON, hold_for_unlanded_parents
from app.services.kanban.task_runner.worktree.workdir_gate import WORKDIR_TOO_BROAD_REASON, hold_for_unusable_workdir

HOME = str(Path.home())


@pytest.fixture
async def store() -> InMemoryKanbanStore:
    board_store = InMemoryKanbanStore()
    await board_store.save_board(KanbanBoard(board_id="b1", name="Board"))
    return board_store


def _folder(root: Path, name: str) -> str:
    folder = root / name
    folder.mkdir()
    return str(folder)


# --- the working folders ---------------------------------------------------------------------------------------


async def test_a_task_is_held_when_any_of_its_further_repositories_is_too_broad(
    store: InMemoryKanbanStore, tmp_path: Path
) -> None:
    task = await store.save_task(
        KanbanTask(task_id="t1", board_id="b1", title="Task", workspace_path=_folder(tmp_path, "api"), extra_repos=[HOME])
    )

    held = await hold_for_unusable_workdir(store, task)

    assert held is not None
    assert held.is_blocked
    assert held.block_kind == BlockKind.HUMAN
    assert held.blocked_reason == WORKDIR_TOO_BROAD_REASON


async def test_a_task_whose_repositories_are_all_ordinary_folders_is_not_held(store: InMemoryKanbanStore, tmp_path: Path) -> None:
    task = await store.save_task(
        KanbanTask(
            task_id="t1",
            board_id="b1",
            title="Task",
            workspace_path=_folder(tmp_path, "api"),
            extra_repos=[_folder(tmp_path, "web"), _folder(tmp_path, "docs")],
        )
    )

    assert await hold_for_unusable_workdir(store, task) is None


# --- the parents' merges ---------------------------------------------------------------------------------------


async def _failed_parent(store: InMemoryKanbanStore, working: str, *further: str) -> KanbanTask:
    parent = await store.save_task(
        KanbanTask(
            task_id="parent01",
            board_id="b1",
            title="parent",
            status=TaskStatus.COMPLETED,
            branch="main",
            workspace_path=working,
            extra_repos=list(further),
        )
    )
    await store.append_event(parent.task_id, TaskEventKind.MERGE_CONFLICT, payload={"branch": "main", "message": "conflict"})
    return parent


async def _dependent(store: InMemoryKanbanStore, parent: KanbanTask, working: str, *further: str) -> KanbanTask:
    child = await store.save_task(
        KanbanTask(
            task_id="child001",
            board_id="b1",
            title="child",
            branch="main",
            workspace_path=working,
            extra_repos=list(further),
        )
    )
    await store.add_edge(parent.task_id, child.task_id)
    return child


async def test_a_parent_that_failed_to_land_in_a_further_repository_of_the_dependent_holds_it(
    store: InMemoryKanbanStore, tmp_path: Path
) -> None:
    api, web = _folder(tmp_path, "api"), _folder(tmp_path, "web")
    parent = await _failed_parent(store, web)
    child = await _dependent(store, parent, api, web)

    held = await hold_for_unlanded_parents(store, child)

    assert held is not None
    assert held.blocked_reason == PARENT_MERGE_FAILED_REASON


async def test_a_parent_that_failed_to_land_in_one_of_its_further_repositories_holds_a_dependent_working_there(
    store: InMemoryKanbanStore, tmp_path: Path
) -> None:
    web, docs = _folder(tmp_path, "web"), _folder(tmp_path, "docs")
    parent = await _failed_parent(store, docs, web)
    child = await _dependent(store, parent, web)

    assert await hold_for_unlanded_parents(store, child) is not None


async def test_a_parent_in_repositories_the_dependent_does_not_work_in_does_not_hold_it(
    store: InMemoryKanbanStore, tmp_path: Path
) -> None:
    api, web = _folder(tmp_path, "api"), _folder(tmp_path, "web")
    docs, infra = _folder(tmp_path, "docs"), _folder(tmp_path, "infra")
    parent = await _failed_parent(store, docs, infra)
    child = await _dependent(store, parent, api, web)

    assert await hold_for_unlanded_parents(store, child) is None
