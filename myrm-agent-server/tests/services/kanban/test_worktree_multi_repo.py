"""A task that spans several repositories works, lands and cleans up in each of them on its own.

[INPUT]
- app.services.kanban.task_runner.worktree (POS: the worktree lifecycle the runner and the move flow call)
- myrm_agent_harness InMemoryKanbanStore + throwaway git repos (real worktrees, real merges, real conflicts)

[OUTPUT]
Pins, against real git, that every repository of a task gets a worktree of its own and the task's work stays out of the
repositories until it lands; that a task lands in all of its repositories, or only in the ones that can take it while
the blocked ones keep their worktree and branch and are named by their folder; that a retry meets only the blocked
repositories; that cleaning up one repository never reaches another's worktree; and that a task of one repository
behaves as it always did.

[POS]
tests/services/kanban/test_worktree_multi_repo.py
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from myrm_agent_harness.toolkits.kanban.stores import InMemoryKanbanStore
from myrm_agent_harness.toolkits.kanban.types import BoardSettings, KanbanBoard, KanbanTask, TaskEventKind

from app.services.kanban.task_runner.worktree import (
    cleanup_worktree,
    merge_task_worktree,
    resolve_extra_workspaces,
    resolve_repos,
    resolve_workspace,
    worktree_dir,
)

TASK_ID = "task0001"
BRANCH = "main"
UNIQUE_BRANCH = f"{BRANCH}-{TASK_ID}"


def _git(cwd: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=check, timeout=30)
    return done.stdout.strip()


def _make_repo(root: Path, name: str) -> Path:
    repo = root / name
    repo.mkdir()
    _git(repo, "init", "-q", "-b", BRANCH)
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "commit.gpgsign", "false")
    (repo / "seed.txt").write_text("seed\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "initial")
    return repo


@pytest.fixture
def repos(tmp_path: Path) -> tuple[Path, Path]:
    return _make_repo(tmp_path, "api"), _make_repo(tmp_path, "web")


@pytest.fixture
async def store() -> InMemoryKanbanStore:
    board_store = InMemoryKanbanStore()
    await board_store.save_board(KanbanBoard(board_id="b1", name="Board"))
    return board_store


async def _task(
    store: InMemoryKanbanStore,
    working: Path | None,
    *further: Path,
    branch: str | None = BRANCH,
    board_default: str | None = None,
) -> KanbanTask:
    if board_default:
        await store.save_board(KanbanBoard(board_id="b1", name="Board", settings=BoardSettings(default_workdir=board_default)))
    return await store.save_task(
        KanbanTask(
            task_id=TASK_ID,
            board_id="b1",
            title="Change the contract in both repositories",
            workspace_path=str(working) if working else None,
            branch=branch,
            extra_repos=[str(repo) for repo in further],
        )
    )


async def _open_worktrees(store: InMemoryKanbanStore, task: KanbanTask) -> list[Path]:
    """Every worktree the task works in, the working folder's first, as a run opens them."""
    workspace = await resolve_workspace(store, task)
    assert workspace is not None
    return [Path(workspace), *(Path(path) for path in await resolve_extra_workspaces(store, task))]


def _worktree(repo: Path) -> Path:
    return Path(worktree_dir(str(repo), BRANCH, TASK_ID))


# --- which repositories a task works in ------------------------------------------------------------------------


async def test_a_task_works_in_its_working_folder_first_and_then_its_further_repositories(
    store: InMemoryKanbanStore, repos: tuple[Path, Path]
) -> None:
    api, web = repos
    task = await _task(store, api, web)

    assert await resolve_repos(store, task) == (str(api), str(web))


async def test_the_working_folder_of_the_board_stands_in_when_the_task_has_none(
    store: InMemoryKanbanStore, repos: tuple[Path, Path]
) -> None:
    api, web = repos
    task = await _task(store, None, web, board_default=str(api))

    assert await resolve_repos(store, task) == (str(api), str(web))


async def test_further_repositories_without_a_working_folder_are_not_worked_in(
    store: InMemoryKanbanStore, repos: tuple[Path, Path]
) -> None:
    _, web = repos
    task = await _task(store, None, web)

    assert await resolve_repos(store, task) == ()
    assert await resolve_extra_workspaces(store, task) == ()


async def test_a_further_repository_equal_to_the_working_folder_is_not_counted_twice(
    store: InMemoryKanbanStore, repos: tuple[Path, Path]
) -> None:
    api, web = repos
    task = await _task(store, api, api, web)

    assert await resolve_repos(store, task) == (str(api), str(web))


# --- working in them -------------------------------------------------------------------------------------------


async def test_each_repository_gets_a_worktree_of_its_own_and_the_repositories_stay_untouched_until_the_task_lands(
    store: InMemoryKanbanStore, repos: tuple[Path, Path]
) -> None:
    api, web = repos
    task = await _task(store, api, web)

    worktrees = await _open_worktrees(store, task)

    assert worktrees == [_worktree(api), _worktree(web)]
    (worktrees[1] / "web-only.txt").write_text("work\n", encoding="utf-8")
    assert not (web / "web-only.txt").exists()
    assert _git(web, "status", "--porcelain", "--untracked-files=no") == ""


async def test_a_task_of_several_repositories_records_which_repository_each_worktree_was_cut_in(
    store: InMemoryKanbanStore, repos: tuple[Path, Path]
) -> None:
    api, web = repos
    task = await _task(store, api, web)

    await _open_worktrees(store, task)
    await _open_worktrees(store, task)  # a run that starts again finds the worktrees and records nothing more

    switched = [event for event in await store.list_events(TASK_ID) if event.kind == TaskEventKind.BRANCH_SWITCHED]
    assert [event.payload["repo"] for event in switched] == [str(api), str(web)]


async def test_a_task_of_one_repository_records_its_worktree_as_it_always_did(
    store: InMemoryKanbanStore, repos: tuple[Path, Path]
) -> None:
    api, _ = repos
    task = await _task(store, api)

    await _open_worktrees(store, task)

    switched = [event for event in await store.list_events(TASK_ID) if event.kind == TaskEventKind.BRANCH_SWITCHED]
    assert [event.payload for event in switched] == [{"branch": BRANCH, "worktree_path": str(_worktree(api))}]


async def test_a_task_without_a_branch_works_in_the_repositories_themselves(
    store: InMemoryKanbanStore, repos: tuple[Path, Path]
) -> None:
    api, web = repos
    task = await _task(store, api, web, branch=None)

    assert await _open_worktrees(store, task) == [api, web]
    assert await merge_task_worktree(store, task) == (True, [])


async def test_a_further_folder_git_cannot_branch_in_is_worked_in_directly(
    store: InMemoryKanbanStore, repos: tuple[Path, Path], tmp_path: Path
) -> None:
    api, _ = repos
    plain = tmp_path / "plain"
    plain.mkdir()
    task = await _task(store, api, plain)

    assert await _open_worktrees(store, task) == [_worktree(api), plain]
    assert await merge_task_worktree(store, task) == (True, [])


# --- landing ---------------------------------------------------------------------------------------------------


async def test_a_task_lands_in_every_repository_it_spans_and_leaves_no_worktree_behind(
    store: InMemoryKanbanStore, repos: tuple[Path, Path]
) -> None:
    api, web = repos
    task = await _task(store, api, web)
    in_api, in_web = await _open_worktrees(store, task)
    (in_api / "api-change.txt").write_text("api\n", encoding="utf-8")
    (in_web / "web-change.txt").write_text("web\n", encoding="utf-8")

    assert await merge_task_worktree(store, task) == (True, [])

    assert (api / "api-change.txt").read_text(encoding="utf-8") == "api\n"
    assert (web / "web-change.txt").read_text(encoding="utf-8") == "web\n"
    for repo in repos:
        assert not _worktree(repo).exists()
        assert _git(repo, "branch", "--list", UNIQUE_BRANCH) == ""


async def test_a_repository_the_task_changed_nothing_in_lands_without_a_merge(
    store: InMemoryKanbanStore, repos: tuple[Path, Path]
) -> None:
    api, web = repos
    task = await _task(store, api, web)
    in_api, _ = await _open_worktrees(store, task)
    (in_api / "api-change.txt").write_text("api\n", encoding="utf-8")
    head_before = _git(web, "rev-parse", "HEAD")

    assert await merge_task_worktree(store, task) == (True, [])

    assert _git(web, "rev-parse", "HEAD") == head_before
    assert not _worktree(web).exists()


async def test_a_repository_that_cannot_take_the_work_keeps_its_worktree_while_the_others_land(
    store: InMemoryKanbanStore, repos: tuple[Path, Path]
) -> None:
    api, web = repos
    task = await _task(store, api, web)
    in_api, in_web = await _open_worktrees(store, task)
    (in_api / "api-change.txt").write_text("api\n", encoding="utf-8")
    (in_web / "seed.txt").write_text("the task's edit\n", encoding="utf-8")
    (web / "seed.txt").write_text("an edit made on the branch meanwhile\n", encoding="utf-8")
    _git(web, "commit", "-qam", "edit on the branch")

    merged, failures = await merge_task_worktree(store, task)

    assert (merged, failures) == (False, [f"{web}: seed.txt"])
    assert (api / "api-change.txt").exists()
    assert not _worktree(api).exists()
    assert _worktree(web).exists()
    assert _git(web, "branch", "--list", UNIQUE_BRANCH) != ""
    assert (web / "seed.txt").read_text(encoding="utf-8") == "an edit made on the branch meanwhile\n"
    assert _git(web, "status", "--porcelain", "--untracked-files=no") == ""


async def test_a_blocked_working_folder_does_not_keep_the_other_repositories_from_landing(
    store: InMemoryKanbanStore, repos: tuple[Path, Path]
) -> None:
    api, web = repos
    task = await _task(store, api, web)
    in_api, in_web = await _open_worktrees(store, task)
    (in_api / "seed.txt").write_text("the task's edit\n", encoding="utf-8")
    (api / "seed.txt").write_text("an edit made on the branch meanwhile\n", encoding="utf-8")
    _git(api, "commit", "-qam", "edit on the branch")
    (in_web / "web-change.txt").write_text("web\n", encoding="utf-8")

    assert await merge_task_worktree(store, task) == (False, [f"{api}: seed.txt"])

    assert (web / "web-change.txt").read_text(encoding="utf-8") == "web\n"
    assert not _worktree(web).exists()
    assert _worktree(api).exists()


async def test_a_retry_meets_only_the_repository_that_was_blocked(store: InMemoryKanbanStore, repos: tuple[Path, Path]) -> None:
    api, web = repos
    task = await _task(store, api, web)
    in_api, in_web = await _open_worktrees(store, task)
    (in_api / "api-change.txt").write_text("api\n", encoding="utf-8")
    (in_web / "seed.txt").write_text("the task's edit\n", encoding="utf-8")
    (web / "seed.txt").write_text("an edit made on the branch meanwhile\n", encoding="utf-8")
    _git(web, "commit", "-qam", "edit on the branch")
    assert await merge_task_worktree(store, task) == (False, [f"{web}: seed.txt"])
    api_head = _git(api, "rev-parse", "HEAD")

    assert await merge_task_worktree(store, task) == (False, [f"{web}: seed.txt"])
    assert _git(api, "rev-parse", "HEAD") == api_head

    _git(in_web, "merge", BRANCH, check=False)
    (in_web / "seed.txt").write_text("resolved by the user\n", encoding="utf-8")
    _git(in_web, "add", "seed.txt")
    _git(in_web, "commit", "-qm", "resolve")

    assert await merge_task_worktree(store, task) == (True, [])
    assert (web / "seed.txt").read_text(encoding="utf-8") == "resolved by the user\n"
    assert _git(api, "rev-parse", "HEAD") == api_head
    assert not _worktree(web).exists()


async def test_repositories_blocked_without_file_conflicts_are_named_by_their_folder(
    store: InMemoryKanbanStore, repos: tuple[Path, Path]
) -> None:
    api, web = repos
    task = await _task(store, api, web, branch="-unusable")
    for repo in repos:
        Path(worktree_dir(str(repo), "-unusable", TASK_ID)).mkdir(parents=True)

    assert await merge_task_worktree(store, task) == (False, [str(api), str(web)])


async def test_a_task_of_one_repository_that_cannot_land_without_file_conflicts_reports_none(
    store: InMemoryKanbanStore, repos: tuple[Path, Path]
) -> None:
    api, _ = repos
    task = await _task(store, api, branch="-unusable")
    Path(worktree_dir(str(api), "-unusable", TASK_ID)).mkdir(parents=True)

    assert await merge_task_worktree(store, task) == (False, [])


async def test_a_task_of_one_repository_names_the_conflicting_files_as_they_are(
    store: InMemoryKanbanStore, repos: tuple[Path, Path]
) -> None:
    api, _ = repos
    task = await _task(store, api)
    (in_api,) = await _open_worktrees(store, task)
    (in_api / "seed.txt").write_text("the task's edit\n", encoding="utf-8")
    (api / "seed.txt").write_text("an edit made on the branch meanwhile\n", encoding="utf-8")
    _git(api, "commit", "-qam", "edit on the branch")

    assert await merge_task_worktree(store, task) == (False, ["seed.txt"])


# --- cleaning up -----------------------------------------------------------------------------------------------


async def test_cleaning_up_removes_the_worktree_in_every_repository(store: InMemoryKanbanStore, repos: tuple[Path, Path]) -> None:
    api, web = repos
    task = await _task(store, api, web)
    await _open_worktrees(store, task)

    assert await cleanup_worktree(store, task) is True

    assert not _worktree(api).exists()
    assert not _worktree(web).exists()


async def test_cleaning_up_keeps_a_worktree_with_unsaved_edits_and_still_removes_the_others(
    store: InMemoryKanbanStore, repos: tuple[Path, Path]
) -> None:
    api, web = repos
    task = await _task(store, api, web)
    _, in_web = await _open_worktrees(store, task)
    (in_web / "unsaved.txt").write_text("the agent's edit, never committed\n", encoding="utf-8")

    assert await cleanup_worktree(store, task) is False

    assert not _worktree(api).exists()
    assert (in_web / "unsaved.txt").exists()
    assert await cleanup_worktree(store, task, force=True) is True
    assert not _worktree(web).exists()


async def test_multi_repo_worktrees_cut_from_target_branch_when_present_else_head(
    store: InMemoryKanbanStore, repos: tuple[Path, Path]
) -> None:
    api, web = repos
    _git(api, "checkout", "-q", "-b", "feature-x")
    (api / "api-feat.txt").write_text("feat\n", encoding="utf-8")
    _git(api, "add", "api-feat.txt")
    _git(api, "commit", "-q", "-m", "api feat")
    _git(api, "checkout", "-q", "main")
    for repo in repos:
        (repo / "main-only.txt").write_text("main\n", encoding="utf-8")
        _git(repo, "add", "main-only.txt")
        _git(repo, "commit", "-q", "-m", "main only")
    task = await _task(store, api, web, branch="feature-x")

    in_api, in_web = await _open_worktrees(store, task)

    assert (in_api / "api-feat.txt").exists() and not (in_api / "main-only.txt").exists()
    assert (in_web / "main-only.txt").exists()
