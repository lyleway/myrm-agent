"""The guards of the kanban worktree flows that only a real repository shows.

[INPUT]
- app.services.kanban.task_runner.worktree (POS: create / merge / clean up a task's worktree)

[OUTPUT]
- Real ``git`` runs: a task's worktree is kept out of the repository's status and creating it twice is harmless; a
  target branch git could read as an option neither commits the worktree nor reaches git; a task that changed nothing
  never switches the branch the user has checked out; a worktree that is already gone counts as cleaned up; a failed
  commit count never skips a merge.

[POS]
Behaviour tests for ``lifecycle``, ``cleanup`` and ``merge``: each case pins one decision that the end state alone does
not show (a status the user sees, a branch the user is on, a commit nobody asked for).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from myrm_agent_harness.api import InMemoryKanbanStore
from myrm_agent_harness.toolkits.kanban.types import KanbanBoard, KanbanTask

from app.services.kanban.task_runner.worktree import cleanup_worktree, create_worktree, merge_task_worktree
from app.services.kanban.task_runner.worktree import lifecycle as lifecycle_module
from app.services.kanban.task_runner.worktree import merge as merge_module
from app.services.kanban.task_runner.worktree.lifecycle import worktree_dir
from app.services.kanban.task_runner.worktree.merge import _ensure_target_branch_checked_out

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False, timeout=30)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    for args in (
        ("init", "-q", "-b", "main"),
        ("config", "user.email", "test@example.com"),
        ("config", "user.name", "Test User"),
        ("config", "commit.gpgsign", "false"),
    ):
        _git(root, *args)
    (root / "a.txt").write_text("v1\n", encoding="utf-8")
    _git(root, "add", ".")
    assert _git(root, "commit", "-q", "-m", "initial").returncode == 0
    return root


async def _task(store: InMemoryKanbanStore, base: Path, branch: str, task_id: str = "taskAAAA") -> KanbanTask:
    await store.save_board(KanbanBoard(board_id="b1", name="Board"))
    return await store.save_task(
        KanbanTask(task_id=task_id, board_id="b1", title="Task", workspace_path=str(base), branch=branch)
    )


async def test_a_created_worktree_is_kept_out_of_the_repository_status(repo: Path) -> None:
    created = await create_worktree(str(repo), "main", "taskAAAA")

    assert isinstance(created, str)
    assert _git(repo, "status", "--porcelain").stdout == ""
    assert "/.worktrees/" in (repo / ".git" / "info" / "exclude").read_text()


async def test_creating_the_worktree_of_a_task_twice_answers_with_the_same_directory(repo: Path) -> None:
    first = await create_worktree(str(repo), "main", "taskAAAA")
    second = await create_worktree(str(repo), "main", "taskAAAA")

    assert isinstance(first, str)
    assert second == first


async def test_a_target_branch_git_could_read_as_an_option_never_commits_the_worktree(repo: Path) -> None:
    store = InMemoryKanbanStore()
    task = await _task(store, repo, "-bad")
    created = await create_worktree(str(repo), "-bad", task.task_id)
    assert created == worktree_dir(str(repo), "-bad", task.task_id)
    (Path(created) / "work.txt").write_text("edit", encoding="utf-8")
    head = _git(Path(created), "rev-parse", "HEAD").stdout

    outcome = await merge_task_worktree(store, task)

    assert outcome == (False, [])
    assert _git(Path(created), "rev-parse", "HEAD").stdout == head
    assert _git(Path(created), "status", "--porcelain").stdout.strip() == "?? work.txt"


async def test_a_task_that_changed_nothing_never_switches_the_branch_the_user_is_on(repo: Path) -> None:
    _git(repo, "branch", "release")
    store = InMemoryKanbanStore()
    task = await _task(store, repo, "release")
    assert isinstance(await create_worktree(str(repo), "release", task.task_id), str)

    outcome = await merge_task_worktree(store, task)

    assert outcome == (True, [])
    assert _git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main"
    assert not Path(worktree_dir(str(repo), "release", task.task_id)).exists()


async def test_a_worktree_that_is_already_gone_counts_as_cleaned_up(repo: Path) -> None:
    store = InMemoryKanbanStore()
    task = await _task(store, repo, "main")

    assert await cleanup_worktree(store, task, force=True) is True


async def test_a_commit_count_that_cannot_be_read_never_skips_a_merge(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = InMemoryKanbanStore()
    task = await _task(store, repo, "main")
    created = await create_worktree(str(repo), "main", task.task_id)
    assert isinstance(created, str)
    (Path(created) / "work.txt").write_text("edit\n", encoding="utf-8")

    async def unreadable(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(lifecycle_module, "commits_ahead", unreadable)

    outcome = await merge_task_worktree(store, task)

    assert outcome == (True, [])
    assert (repo / "work.txt").read_text(encoding="utf-8") == "edit\n"


@pytest.mark.parametrize("name", ["-x", "--detach", "a..b", ""])
async def test_a_target_branch_git_could_read_as_an_option_is_refused_before_git_starts(
    repo: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    started: list[object] = []

    async def spy(*args: object, **_kwargs: object) -> None:
        started.append(args)
        raise RuntimeError("git must not run for an unusable branch name")

    monkeypatch.setattr(merge_module, "run_git", spy)

    assert await _ensure_target_branch_checked_out(str(repo), name) is False
    assert started == []


async def test_an_unresolved_merge_in_a_task_worktree_is_not_committed_or_landed(repo: Path) -> None:
    store = InMemoryKanbanStore()
    task = await _task(store, repo, "main", task_id="taskCONF")
    created = await create_worktree(str(repo), "main", task.task_id)
    assert isinstance(created, str)
    wt = Path(created)
    (wt / "a.txt").write_text("task\n", encoding="utf-8")
    assert _git(wt, "commit", "-q", "-am", "task edit").returncode == 0
    (repo / "a.txt").write_text("main\n", encoding="utf-8")
    assert _git(repo, "commit", "-q", "-am", "main edit").returncode == 0
    assert _git(wt, "merge", "main").returncode != 0

    outcome = await merge_task_worktree(store, task)

    assert outcome == (False, [])
    assert wt.exists()
    assert (wt / ".git").exists()
    assert _git(wt, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0
    assert "<<<<<<<" not in (repo / "a.txt").read_text(encoding="utf-8")


async def test_a_detached_head_with_own_commit_in_a_task_worktree_is_preserved(repo: Path) -> None:
    store = InMemoryKanbanStore()
    task = await _task(store, repo, "main", task_id="taskDETA")
    created = await create_worktree(str(repo), "main", task.task_id)
    assert isinstance(created, str)
    wt = Path(created)
    assert _git(wt, "checkout", "-q", "--detach", "HEAD").returncode == 0
    (wt / "detached.txt").write_text("keep\n", encoding="utf-8")
    assert _git(wt, "add", "detached.txt").returncode == 0
    assert _git(wt, "commit", "-q", "-m", "detached work").returncode == 0

    outcome = await merge_task_worktree(store, task)

    assert outcome == (False, [])
    assert wt.exists()
    assert (wt / "detached.txt").read_text(encoding="utf-8") == "keep\n"
