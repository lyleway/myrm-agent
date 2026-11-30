"""The kanban worktree flows run no program or transport a repository's own config names.

[INPUT]
- app.services.kanban.task_runner.worktree (POS: create / merge / clean up a task's worktree)
- app.services.kanban.race_lane_diff (POS: lane diff review reads)

[OUTPUT]
- Real ``git`` runs in a repository whose config names marker-writing programs: ``core.fsmonitor`` and a merge driver
  each fire on the plain command and stay silent through the flows a board runs outside the agent sandbox; a refused lane
  read is a failed command, not an exception.

[POS]
Wiring tests for the board's side: the harness proves its git toolkit never runs such a program (see
``tests/toolkits/git_workspace/test_hostile_repo.py`` there), these prove the board's flows go through that toolkit and
not through a bare ``git``.
"""

from __future__ import annotations

import importlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from myrm_agent_harness.api import InMemoryKanbanStore
from myrm_agent_harness.api.security import GitHardeningError
from myrm_agent_harness.toolkits.kanban.types import KanbanBoard, KanbanTask

from app.services.kanban.task_runner.worktree import cleanup_worktree, create_worktree, merge_task_worktree

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("git") is None, reason="needs POSIX shell scripts and git"
)


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False, timeout=30)


def _program(markers: Path, name: str, body: str = "") -> str:
    script = markers.parent / f"{name}.sh"
    script.write_text(f"#!/bin/sh\ntouch '{markers}/{name}'\n{body}\n")
    script.chmod(0o755)
    return str(script)


def _fired(markers: Path) -> set[str]:
    return {entry.name for entry in markers.iterdir()}


def _clear(markers: Path) -> None:
    for entry in markers.iterdir():
        entry.unlink()


@pytest.fixture(autouse=True)
def _isolated_git_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No user or system git config, and no inherited transport allow-list, in the toolkit's own environment."""
    global_config = tmp_path / "global.gitconfig"
    global_config.write_text("")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))
    monkeypatch.delenv("GIT_ALLOW_PROTOCOL", raising=False)


@pytest.fixture
def markers(tmp_path: Path) -> Path:
    directory = tmp_path / "markers"
    directory.mkdir()
    return directory


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _git(workspace, "init", "-q", "-b", "main")
    _git(workspace, "config", "user.email", "a@example.com")
    _git(workspace, "config", "user.name", "a")
    (workspace / "f.txt").write_text("one\n")
    _git(workspace, "add", "f.txt")
    _git(workspace, "commit", "-q", "-m", "init")
    return workspace


async def _seed_task(store: InMemoryKanbanStore, base: Path) -> KanbanTask:
    await store.save_board(KanbanBoard(board_id="b1", name="Board"))
    return await store.save_task(
        KanbanTask(task_id="thostile", board_id="b1", title="Task", workspace_path=str(base), branch="main")
    )


@pytest.mark.asyncio
async def test_cleaning_up_a_worktree_does_not_run_the_repositorys_fsmonitor(repo: Path, markers: Path) -> None:
    store = InMemoryKanbanStore()
    task = await _seed_task(store, repo)
    worktree = await create_worktree(str(repo), "main", task.task_id)
    assert isinstance(worktree, str)
    (Path(worktree) / "edit.txt").write_text("uncommitted\n")
    _git(Path(worktree), "status", "--porcelain")  # an index must exist before git consults the monitor
    _git(repo, "config", "core.fsmonitor", _program(markers, "fsmonitor"))
    _git(Path(worktree), "status", "--porcelain")
    if "fsmonitor" not in _fired(markers):
        pytest.skip("this git build does not run fsmonitor for `git status`")
    _clear(markers)

    removed = await cleanup_worktree(store, task)

    assert removed is False, "a worktree with uncommitted edits is preserved"
    assert _fired(markers) == set()


@pytest.mark.asyncio
async def test_merging_a_task_does_not_run_the_repositorys_merge_driver(repo: Path, markers: Path) -> None:
    store = InMemoryKanbanStore()
    task = await _seed_task(store, repo)
    worktree = await create_worktree(str(repo), "main", task.task_id)
    assert isinstance(worktree, str)
    (Path(worktree) / "f.txt").write_text("one\ntask\n")
    _git(Path(worktree), "commit", "-q", "-am", "task edits f.txt")
    (repo / ".gitattributes").write_text("f.txt merge=evil\n")
    (repo / "f.txt").write_text("one\nmain\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "main edits f.txt and names a driver")
    _git(repo, "config", "merge.evil.driver", _program(markers, "driver", "exit 0"))
    _git(repo, "merge", "-q", "--no-ff", "-m", "m", "main-thostile")
    if "driver" not in _fired(markers):
        pytest.skip("this git build does not run the merge driver here")
    _git(repo, "reset", "-q", "--hard", "ORIG_HEAD")
    _clear(markers)

    merged, _conflicts = await merge_task_worktree(store, task)

    assert merged is False
    assert _fired(markers) == set()
    assert _git(repo, "status", "--porcelain").stdout == "", "a refused merge must leave the repository usable"
    assert Path(worktree).exists(), "the task's work is preserved when its merge is refused"


@pytest.mark.asyncio
async def test_a_refused_lane_read_is_a_failed_command_not_an_exception(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def refuse(*_args: object, **_kwargs: object) -> None:
        raise GitHardeningError("refused")

    importlib.import_module("app.services.kanban.race_orchestrator")  # the pair only imports in this order
    lane_diff = importlib.import_module("app.services.kanban.race_lane_diff")
    monkeypatch.setattr(lane_diff, "run_git", refuse)

    result = await lane_diff._run_lane_git(str(repo), ("diff", "--numstat", "a...b", "--"))

    assert result.returncode == 1
    assert "refused" in result.stderr
