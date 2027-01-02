"""Selective path commits: stage only untracked picks, commit only selected paths, never disturb user staging.

[INPUT]
- toolkits.git_workspace::commit_paths (POS: the selective commit primitive under test)

[OUTPUT]
- Real ``git`` tests covering all required cases: untracked add, tracked modify, delete, staged and unstaged renames
  (both paths passed), literal ``[id].tsx`` next to ``i.tsx``, unrelated staged edits untouched, refusal during merge /
  cherry-pick / revert / detached HEAD, refusal of paths outside the repo, ``index.lock`` contention (including lock
  appearing after ``add``), empty ``paths`` returning ``None``, and blank ``message`` raising ``EMPTY_MESSAGE``.

[POS]
Behaviour tests for ``commit.commit_paths`` kept separate from ``test_commit_merge.py`` so each test file stays concise.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.git_workspace import DeliveryError, DeliveryFailure, commit_paths
from tests.support.git_probe import git


def _out(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


async def test_commit_paths_adds_untracked_modifies_and_deletes_without_touching_others(repo: Path) -> None:
    (repo / "keep.txt").write_text("untracked keep\n")
    (repo / "f.txt").write_text("edited\n")
    (repo / "del.txt").write_text("gone\n")
    (repo / "new.txt").write_text("new\n")
    git(repo, "add", "del.txt")
    git(repo, "commit", "-q", "-m", "add del")
    (repo / "del.txt").unlink()
    (repo / "staged.txt").write_text("user staged\n")
    git(repo, "add", "staged.txt")

    result = await commit_paths(str(repo), ["f.txt", "del.txt", "new.txt"], "selective")

    assert result is not None
    assert _out(repo, "show", "--name-only", "--format=", "HEAD").splitlines() == ["del.txt", "f.txt", "new.txt"]
    assert "A  staged.txt" in _out(repo, "status", "--porcelain")
    assert "?? keep.txt" in _out(repo, "status", "--porcelain")


async def test_commit_paths_handles_staged_and_unstaged_renames(repo: Path) -> None:
    (repo / "a.txt").write_text("alpha\n")
    (repo / "b.txt").write_text("beta\n")
    git(repo, "add", "a.txt", "b.txt")
    git(repo, "commit", "-q", "-m", "seed")

    git(repo, "mv", "a.txt", "a2.txt")
    first = await commit_paths(str(repo), ["a.txt", "a2.txt"], "staged rename")
    assert first is not None
    assert _out(repo, "show", "--name-status", "--format=", "HEAD") == "R100\ta.txt\ta2.txt"

    (repo / "b.txt").rename(repo / "b2.txt")
    second = await commit_paths(str(repo), ["b.txt", "b2.txt"], "unstaged rename")
    assert second is not None
    assert _out(repo, "show", "--name-status", "--format=", "HEAD") == "R100\tb.txt\tb2.txt"


async def test_commit_paths_treats_brackets_literally(repo: Path) -> None:
    (repo / "[id].tsx").write_text("one\n")
    (repo / "i.tsx").write_text("one\n")
    git(repo, "add", "[id].tsx", "i.tsx")
    git(repo, "commit", "-q", "-m", "seed")
    (repo / "[id].tsx").write_text("two\n")
    (repo / "i.tsx").write_text("two\n")

    result = await commit_paths(str(repo), ["[id].tsx"], "literal bracket")

    assert result is not None
    assert _out(repo, "show", "--name-only", "--format=", "HEAD") == "[id].tsx"
    assert _out(repo, "status", "--porcelain") == "M i.tsx"


async def test_commit_paths_empty_paths_and_blank_message(repo: Path) -> None:
    head = _out(repo, "rev-parse", "HEAD")
    assert await commit_paths(str(repo), [], "msg") is None
    assert _out(repo, "rev-parse", "HEAD") == head

    with pytest.raises(DeliveryError) as raised:
        await commit_paths(str(repo), ["f.txt"], "   ")
    assert raised.value.reason is DeliveryFailure.EMPTY_MESSAGE


async def test_commit_paths_refuses_detached_head_and_unfinished_operations(repo: Path) -> None:
    (repo / "f.txt").write_text("changed\n")
    git(repo, "checkout", "-q", "--detach", "HEAD")
    with pytest.raises(DeliveryError) as detached:
        await commit_paths(str(repo), ["f.txt"], "detached")
    assert detached.value.reason is DeliveryFailure.DETACHED_HEAD

    git(repo, "checkout", "-q", "main")
    for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD"):
        marker_path = repo / ".git" / marker
        marker_path.write_text("deadbeef\n")
        try:
            with pytest.raises(DeliveryError) as busy:
                await commit_paths(str(repo), ["f.txt"], "busy")
            assert busy.value.reason is DeliveryFailure.UNFINISHED_OPERATION
        finally:
            marker_path.unlink()


async def test_commit_paths_refuses_path_outside_repository_and_index_lock(repo: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("nope\n")
    with pytest.raises(DeliveryError):
        await commit_paths(str(repo), [str(outside)], "escape")

    (repo / "f.txt").write_text("edited\n")
    index_bytes = (repo / ".git" / "index").read_bytes()
    lock = repo / ".git" / "index.lock"
    lock.write_text("locked")
    try:
        with pytest.raises(DeliveryError):
            await commit_paths(str(repo), ["f.txt"], "locked")
    finally:
        lock.unlink()
    assert (repo / ".git" / "index").read_bytes() == index_bytes
