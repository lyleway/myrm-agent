"""Sandboxed landing into a target branch without ever switching the user's folder.

[INPUT]
- toolkits.git_workspace.landing::land_branch, LandingResult, LandingStatus

[OUTPUT]
- Real ``git`` tests covering: entry checks (unresolved merge, detached HEAD, dirty worktree), user folder states
  (mid-merge on target, dirty on another branch, dirty conflicting vs non-conflicting on target), target occupied by
  rebase/bisect (and branch-prefix non-match ``main-hotfix``), second worktree clean vs rebasing, true conflict,
  ignored file overwritten by target, 4-way and 8-way asyncio concurrency via CAS, missing target created without
  switching checkout, and interrupted landing recovery vs foreign state refusal.

[POS]
Behaviour tests for ``toolkits.git_workspace.landing``. Every test runs real ``git`` in ``tmp_path``.
"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

from myrm_agent_harness.toolkits.git_workspace import add_worktree
from myrm_agent_harness.toolkits.git_workspace.landing import LandingStatus, land_branch
from tests.support.git_probe import git


def _run(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False)


def _out(cwd: Path, *args: str) -> str:
    return _run(cwd, *args).stdout.strip()


def _commit(cwd: Path, name: str, content: str, message: str) -> str:
    target = cwd / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    git(cwd, "add", name)
    git(cwd, "commit", "-q", "-m", message)
    return _out(cwd, "rev-parse", "HEAD")


async def _task_wt(repo: Path, tmp_path: Path, branch: str = "task-1") -> Path:
    wt = await add_worktree(str(repo), branch, str(tmp_path / branch), context="test")
    assert isinstance(wt, str)
    return Path(wt)


async def test_entry_refuses_dirty_detached_or_mid_merge_worktree(repo: Path, tmp_path: Path) -> None:
    wt = await _task_wt(repo, tmp_path)
    _commit(wt, "t.txt", "task\n", "task")
    main_before = _out(repo, "rev-parse", "main")

    # Dirty worktree
    (wt / "dirty.txt").write_text("x\n")
    res = await land_branch(str(repo), str(wt), "task-1", "main", "Merge task-1")
    assert res.status is LandingStatus.REFUSED
    assert _out(repo, "rev-parse", "main") == main_before
    (wt / "dirty.txt").unlink()

    # Detached HEAD with own commit
    git(wt, "checkout", "-q", "--detach", "HEAD")
    _commit(wt, "orphan.txt", "o\n", "orphan")
    res = await land_branch(str(repo), str(wt), "task-1", "main", "Merge task-1")
    assert res.status is LandingStatus.REFUSED
    assert _out(repo, "rev-parse", "main") == main_before
    git(wt, "checkout", "-q", "task-1")

    # Unresolved merge inside task worktree
    _commit(repo, "f.txt", "main-edit\n", "main edit")
    _commit(wt, "f.txt", "task-edit\n", "task edit")
    assert _run(wt, "merge", "main").returncode != 0
    merge_head = (Path(_out(wt, "rev-parse", "--path-format=absolute", "--git-dir")) / "MERGE_HEAD").read_text()
    res = await land_branch(str(repo), str(wt), "task-1", "main", "Merge task-1")
    assert res.status is LandingStatus.REFUSED
    assert (Path(_out(wt, "rev-parse", "--path-format=absolute", "--git-dir")) / "MERGE_HEAD").read_text() == merge_head


async def test_user_folder_mid_merge_is_untouched_and_landing_refused(repo: Path, tmp_path: Path) -> None:
    wt = await _task_wt(repo, tmp_path)
    _commit(wt, "t.txt", "task\n", "task")
    git(repo, "checkout", "-q", "-b", "other")
    _commit(repo, "f.txt", "other\n", "other")
    git(repo, "checkout", "-q", "main")
    _commit(repo, "f.txt", "main\n", "main")
    assert _run(repo, "merge", "other").returncode != 0
    (repo / "f.txt").write_text("user half resolved\n")
    main_before = _out(repo, "rev-parse", "main")

    res = await land_branch(str(repo), str(wt), "task-1", "main", "Merge task-1")

    assert res.status is LandingStatus.REFUSED
    assert _out(repo, "rev-parse", "main") == main_before
    assert (repo / ".git" / "MERGE_HEAD").exists()
    assert (repo / "f.txt").read_text() == "user half resolved\n"
    assert _out(wt, "symbolic-ref", "--short", "HEAD") == "task-1"


async def test_user_dirty_on_other_branch_and_missing_target_never_switches_folder(repo: Path, tmp_path: Path) -> None:
    wt = await _task_wt(repo, tmp_path)
    task_tip = _commit(wt, "feat.txt", "feat\n", "feat")
    (repo / "f.txt").write_text("user uncommitted\n")

    res = await land_branch(str(repo), str(wt), "task-1", "feature-x", "Merge task-1")

    assert res.status is LandingStatus.LANDED
    assert _out(repo, "symbolic-ref", "--short", "HEAD") == "main"
    assert (repo / "f.txt").read_text() == "user uncommitted\n"
    assert _out(repo, "rev-parse", "feature-x^2") == task_tip
    assert _out(wt, "symbolic-ref", "--short", "HEAD") == "task-1"


async def test_user_dirty_on_target_same_file_refused_different_file_lands(repo: Path, tmp_path: Path) -> None:
    wt = await _task_wt(repo, tmp_path)
    _commit(wt, "t.txt", "task\n", "task")
    (repo / "t.txt").write_text("user t\n")
    res = await land_branch(str(repo), str(wt), "task-1", "main", "Merge task-1")
    assert res.status is LandingStatus.REFUSED
    assert (repo / "t.txt").read_text() == "user t\n"
    (repo / "t.txt").unlink()

    (repo / "f.txt").write_text("user f\n")
    res = await land_branch(str(repo), str(wt), "task-1", "main", "Merge task-1")
    assert res.status is LandingStatus.LANDED
    assert (repo / "t.txt").read_text() == "task\n"
    assert (repo / "f.txt").read_text() == "user f\n"
    assert _out(wt, "symbolic-ref", "--short", "HEAD") == "task-1"


async def test_target_busy_in_rebase_or_bisect_refused_while_prefix_or_other_branch_lands(
    repo: Path, tmp_path: Path
) -> None:
    wt = await _task_wt(repo, tmp_path)
    _commit(wt, "t.txt", "task\n", "task")
    main_before = _out(repo, "rev-parse", "main")

    # Rebasing main itself -> refused
    rb = repo / ".git" / "rebase-merge"
    rb.mkdir()
    (rb / "head-name").write_text("refs/heads/main\n")
    assert (await land_branch(str(repo), str(wt), "task-1", "main", "Merge task-1")).status is LandingStatus.REFUSED
    assert _out(repo, "rev-parse", "main") == main_before

    # Rebasing main-hotfix -> allowed (must not prefix-match main)
    (rb / "head-name").write_text("refs/heads/main-hotfix\n")
    git(repo, "checkout", "-q", "--detach", "HEAD")
    res = await land_branch(str(repo), str(wt), "task-1", "main", "Merge task-1")
    assert res.status is LandingStatus.LANDED
    (rb / "head-name").unlink()
    rb.rmdir()

    # Bisecting main in a second worktree -> refused
    wt2 = await _task_wt(repo, tmp_path, "task-2")
    _commit(wt2, "t2.txt", "task2\n", "task2")
    git(repo, "checkout", "-q", "main")
    bisect_file = repo / ".git" / "BISECT_START"
    bisect_file.write_text("main\n")
    try:
        main_now = _out(repo, "rev-parse", "main")
        assert (await land_branch(str(repo), str(wt2), "task-2", "main", "Merge task-2")).status is LandingStatus.REFUSED
        assert _out(repo, "rev-parse", "main") == main_now
    finally:
        bisect_file.unlink()


async def test_second_worktree_with_target_clean_updates_and_rebasing_refuses(repo: Path, tmp_path: Path) -> None:
    wt = await _task_wt(repo, tmp_path)
    _commit(wt, "t.txt", "task\n", "task")
    git(repo, "branch", "target")
    wt_target = Path(await add_worktree(str(repo), "target", str(tmp_path / "wt-target"), context="test"))
    # Clean second worktree gets fast-forwarded
    res = await land_branch(str(repo), str(wt), "task-1", "target", "Merge task-1")
    assert res.status is LandingStatus.LANDED
    assert (wt_target / "t.txt").read_text() == "task\n"

    # Rebasing second worktree refuses
    wt2 = await _task_wt(repo, tmp_path, "task-2")
    _commit(wt2, "t2.txt", "task2\n", "task2")
    git_dir2 = Path(_out(wt_target, "rev-parse", "--path-format=absolute", "--git-dir"))
    rb2 = git_dir2 / "rebase-apply"
    rb2.mkdir()
    (rb2 / "head-name").write_text("refs/heads/target\n")
    try:
        assert (await land_branch(str(repo), str(wt2), "task-2", "target", "Merge task-2")).status is LandingStatus.REFUSED
        assert not (wt_target / "t2.txt").exists()
    finally:
        (rb2 / "head-name").unlink()
        rb2.rmdir()


async def test_true_conflict_returns_conflict_files_and_restores_worktree(repo: Path, tmp_path: Path) -> None:
    wt = await _task_wt(repo, tmp_path)
    _commit(wt, "f.txt", "task\n", "task edit")
    main_before = _commit(repo, "f.txt", "main\n", "main edit")

    res = await land_branch(str(repo), str(wt), "task-1", "main", "Merge task-1")

    assert res.status is LandingStatus.CONFLICT
    assert res.conflicts == ("f.txt",)
    assert _out(repo, "rev-parse", "main") == main_before
    assert _out(wt, "symbolic-ref", "--short", "HEAD") == "task-1"
    assert _out(wt, "status", "--porcelain") == ""


async def test_ignored_file_in_task_worktree_overwritten_by_target(repo: Path, tmp_path: Path) -> None:
    (repo / ".gitignore").write_text("gen.txt\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-q", "-m", "ignore gen")
    wt = await _task_wt(repo, tmp_path)
    _commit(wt, "t.txt", "task\n", "task")
    (wt / "gen.txt").write_text("ignored\n")
    (repo / "gen.txt").write_text("tracked\n")
    git(repo, "add", "-f", "gen.txt")
    git(repo, "commit", "-q", "-m", "track gen")

    res = await land_branch(str(repo), str(wt), "task-1", "main", "Merge task-1")

    assert res.status is LandingStatus.LANDED
    assert (repo / "t.txt").read_text() == "task\n"


async def test_noop_when_task_branch_already_ancestor_of_target(repo: Path, tmp_path: Path) -> None:
    wt = await _task_wt(repo, tmp_path)
    res = await land_branch(str(repo), str(wt), "task-1", "main", "Merge task-1")
    assert res.status is LandingStatus.NOOP


async def test_concurrent_four_way_cas_landing_all_succeed(repo: Path, tmp_path: Path) -> None:
    git(repo, "branch", "target")
    tasks: list[tuple[Path, str]] = []
    for i in range(4):
        name = f"lane-{i}"
        wt = await _task_wt(repo, tmp_path, name)
        _commit(wt, f"f{i}.txt", f"{i}\n", name)
        tasks.append((wt, name))

    results = await asyncio.gather(
        *(land_branch(str(repo), str(wt), name, "target", f"Merge {name}") for wt, name in tasks)
    )

    assert all(r.status is LandingStatus.LANDED for r in results)
    for i in range(4):
        assert _out(repo, "show", f"target:f{i}.txt") == str(i)


async def test_concurrent_eight_way_cas_landing_never_drops_commits(repo: Path, tmp_path: Path) -> None:
    git(repo, "branch", "target")
    tasks: list[tuple[Path, str]] = []
    for i in range(8):
        name = f"lane-{i}"
        wt = await _task_wt(repo, tmp_path, name)
        _commit(wt, f"e{i}.txt", f"{i}\n", name)
        tasks.append((wt, name))

    results = await asyncio.gather(
        *(land_branch(str(repo), str(wt), name, "target", f"Merge {name}") for wt, name in tasks)
    )

    landed = [i for i, r in enumerate(results) if r.status is LandingStatus.LANDED]
    refused = [i for i, r in enumerate(results) if r.status is LandingStatus.REFUSED]
    assert len(landed) >= 4
    assert len(landed) + len(refused) == 8
    for i in landed:
        assert _out(repo, "show", f"target:e{i}.txt") == str(i)
    for i in refused:
        assert _out(tasks[i][0], "symbolic-ref", "--short", "HEAD") == f"lane-{i}"


async def test_prunable_unrelated_worktree_does_not_block_landing(repo: Path, tmp_path: Path) -> None:
    import shutil

    stale = await _task_wt(repo, tmp_path, "stale-gone")
    shutil.rmtree(stale)
    assert "prunable" in _out(repo, "worktree", "list", "--porcelain")

    wt = await _task_wt(repo, tmp_path, "task-ok")
    _commit(wt, "ok.txt", "ok\n", "ok")

    res = await land_branch(str(repo), str(wt), "task-ok", "main", "Merge task-ok")

    assert res.status is LandingStatus.LANDED
    assert (repo / "ok.txt").read_text(encoding="utf-8") == "ok\n"


async def test_interrupted_landing_recovery_and_foreign_state_refusal(repo: Path, tmp_path: Path) -> None:
    msg = "Merge kanban task t1"
    # Case 1: detached clean at target tip (no head-only commits)
    wt1 = await _task_wt(repo, tmp_path, "task-a")
    _commit(wt1, "a.txt", "a\n", "a")
    git(wt1, "checkout", "-q", "--detach", "main")
    assert (await land_branch(str(repo), str(wt1), "task-a", "main", msg)).status is LandingStatus.LANDED

    # Case 2: interrupted conflict with matching MERGE_MSG
    wt2 = await _task_wt(repo, tmp_path, "task-b")
    _commit(wt2, "b.txt", "b\n", "b")
    git(wt2, "checkout", "-q", "--detach", "main")
    git_dir2 = Path(_out(wt2, "rev-parse", "--path-format=absolute", "--git-dir"))
    (git_dir2 / "MERGE_HEAD").write_text(_out(wt2, "rev-parse", "task-b") + "\n")
    (git_dir2 / "MERGE_MSG").write_text(f"{msg}\n\nConflicts:\n\tx\n")
    assert (await land_branch(str(repo), str(wt2), "task-b", "main", msg)).status is LandingStatus.LANDED

    # Case 3: merge commit created but HEAD not yet restored to task branch
    wt3 = await _task_wt(repo, tmp_path, "task-c")
    _commit(wt3, "c.txt", "c\n", "c")
    git(wt3, "checkout", "-q", "--detach", "main")
    git(wt3, "merge", "--no-ff", "-m", msg, "task-c")
    assert (await land_branch(str(repo), str(wt3), "task-c", "main", msg)).status is LandingStatus.LANDED
    assert _out(wt3, "symbolic-ref", "--short", "HEAD") == "task-c"

    # Foreign merge with different MERGE_MSG -> refused untouched
    wt4 = await _task_wt(repo, tmp_path, "task-d")
    _commit(wt4, "d.txt", "d\n", "d")
    git(wt4, "checkout", "-q", "--detach", "main")
    git_dir4 = Path(_out(wt4, "rev-parse", "--path-format=absolute", "--git-dir"))
    (git_dir4 / "MERGE_HEAD").write_text(_out(wt4, "rev-parse", "task-d") + "\n")
    (git_dir4 / "MERGE_MSG").write_text("User manual merge\n")
    assert (await land_branch(str(repo), str(wt4), "task-d", "main", msg)).status is LandingStatus.REFUSED
    assert (git_dir4 / "MERGE_HEAD").exists()
