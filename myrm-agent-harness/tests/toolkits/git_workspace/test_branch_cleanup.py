"""What deleting a branch would lose, and forgetting worktrees whose directory is gone.

[INPUT]
- toolkits.git_workspace (POS: branch_only_commits / prune_worktrees / add_worktree)

[OUTPUT]
- Real ``git`` runs: a branch's own commits are counted and a commit another branch, a remote-tracking branch or a tag
  also reaches is not; an unanswerable question is ``None``, never a count; a worktree whose directory is gone is
  forgotten and one that is there stays.

[POS]
Behaviour tests for the cleanup half of ``worktree``: a host that removes a worktree decides from these answers whether
its branch may go too, so a wrong ``0`` is lost work and a wrong ``None`` only leaves a branch behind.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path

import pytest

from myrm_agent_harness.core.security.safe_git import GitHardeningError
from myrm_agent_harness.toolkits.git_workspace import (
    ProcessResult,
    add_worktree,
    branch_only_commits,
    prune_worktrees,
)
from myrm_agent_harness.toolkits.git_workspace import worktree as worktree_module
from tests.support.git_probe import git


def _out(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


def _commit(repo: Path, name: str) -> None:
    (repo / name).write_text(name)
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", name)


def _branch_with_commits(repo: Path, branch: str, *names: str) -> None:
    git(repo, "checkout", "-q", "-b", branch)
    for name in names:
        _commit(repo, name)
    git(repo, "checkout", "-q", "main")


@pytest.mark.parametrize("branch", ["lane", "myrm/chat-1a2b3c4d"])
async def test_the_commits_only_the_branch_has_are_counted(repo: Path, branch: str) -> None:
    _branch_with_commits(repo, branch, "one.txt", "two.txt")

    assert await branch_only_commits(str(repo), branch) == 2


async def test_a_branch_without_commits_of_its_own_has_none(repo: Path) -> None:
    git(repo, "branch", "lane")

    assert await branch_only_commits(str(repo), "lane") == 0


async def test_a_branch_whose_commits_reached_another_branch_has_none(repo: Path) -> None:
    _branch_with_commits(repo, "lane", "one.txt")
    git(repo, "merge", "-q", "--ff-only", "lane")

    assert await branch_only_commits(str(repo), "lane") == 0


async def test_a_branch_at_the_same_tip_as_another_branch_has_none(repo: Path) -> None:
    _branch_with_commits(repo, "lane", "one.txt")
    git(repo, "branch", "twin", "lane")

    assert await branch_only_commits(str(repo), "lane") == 0


async def test_commits_a_remote_tracking_branch_has_are_not_the_branchs_own(repo: Path) -> None:
    _branch_with_commits(repo, "lane", "one.txt", "two.txt")
    git(repo, "update-ref", "refs/remotes/origin/lane", "lane~1")

    assert await branch_only_commits(str(repo), "lane") == 1
    git(repo, "update-ref", "refs/remotes/origin/lane", "lane")
    assert await branch_only_commits(str(repo), "lane") == 0


async def test_a_commit_a_tag_keeps_reachable_is_not_the_branchs_own(repo: Path) -> None:
    _branch_with_commits(repo, "lane", "one.txt")
    git(repo, "tag", "v1", "lane")

    assert await branch_only_commits(str(repo), "lane") == 0


async def test_a_tag_with_the_name_of_the_branch_does_not_stand_in_for_it(repo: Path) -> None:
    _branch_with_commits(repo, "lane", "one.txt", "two.txt")
    git(repo, "tag", "lane", "main")

    assert await branch_only_commits(str(repo), "lane") == 2


async def test_a_branch_checked_out_in_a_worktree_is_counted_the_same(repo: Path, tmp_path: Path) -> None:
    target = tmp_path / "wt"
    await add_worktree(str(repo), "lane", str(target), context="test")
    _commit(target, "one.txt")

    assert await branch_only_commits(str(repo), "lane") == 1


async def test_a_branch_that_does_not_exist_cannot_be_counted(repo: Path) -> None:
    assert await branch_only_commits(str(repo), "nope") is None


@pytest.mark.parametrize("name", ["", "-D", "--all", "a..b", "a b", "lane/", "lane~1", "lane^", "lane@{0}"])
async def test_a_name_that_is_not_a_branch_name_is_never_given_to_git(repo: Path, name: str) -> None:
    # ``lane~1`` and ``lane^`` are revisions git would resolve: they must not be counted as if they were the branch.
    _branch_with_commits(repo, "lane", "one.txt", "two.txt")

    assert await branch_only_commits(str(repo), name) is None


async def test_a_directory_that_is_not_a_repository_cannot_be_counted(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()

    assert await branch_only_commits(str(plain), "lane") is None
    assert await branch_only_commits(str(tmp_path / "missing"), "lane") is None


@pytest.mark.parametrize("failure", [GitHardeningError("unsafe"), TimeoutError("slow")])
async def test_a_git_that_cannot_be_run_safely_or_in_time_cannot_count(
    repo: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    async def fail(*_args: object, **_kwargs: object) -> ProcessResult:
        raise failure

    monkeypatch.setattr(worktree_module, "run_git", fail)

    assert await branch_only_commits(str(repo), "lane") is None


async def test_a_git_that_failed_is_not_believed_whatever_it_printed(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failed(*_args: object, **_kwargs: object) -> ProcessResult:
        return ProcessResult([], 128, "0\n", "fatal")

    monkeypatch.setattr(worktree_module, "run_git", failed)

    assert await branch_only_commits(str(repo), "lane") is None


async def test_an_answer_that_is_not_a_number_cannot_be_counted(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def odd(*_args: object, **_kwargs: object) -> ProcessResult:
        return ProcessResult([], 0, "many\n", "")

    monkeypatch.setattr(worktree_module, "run_git", odd)

    assert await branch_only_commits(str(repo), "lane") is None


async def test_a_worktree_whose_directory_is_gone_is_forgotten_and_one_that_is_there_stays(
    repo: Path, tmp_path: Path
) -> None:
    gone, kept = tmp_path / "gone", tmp_path / "kept"
    await add_worktree(str(repo), "gone-lane", str(gone), context="test")
    await add_worktree(str(repo), "kept-lane", str(kept), context="test")
    shutil.rmtree(gone)
    assert str(gone) in _out(repo, "worktree", "list", "--porcelain")

    await prune_worktrees(str(repo))

    listed = _out(repo, "worktree", "list", "--porcelain")
    assert str(gone) not in listed
    assert str(kept) in listed


async def test_pruning_where_git_cannot_run_is_logged_not_raised(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()

    with caplog.at_level(logging.WARNING, logger=worktree_module.logger.name):
        await prune_worktrees(str(plain))

    assert "git worktree prune failed" in caplog.text


async def test_pruning_a_directory_that_is_gone_is_logged_not_raised(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger=worktree_module.logger.name):
        await prune_worktrees(str(tmp_path / "missing"))

    assert "Could not prune the worktrees" in caplog.text


@pytest.mark.parametrize("failure", [GitHardeningError("unsafe"), TimeoutError("slow")])
async def test_pruning_that_cannot_start_or_runs_out_of_time_is_logged_not_raised(
    repo: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, failure: Exception
) -> None:
    async def fail(*_args: object, **_kwargs: object) -> ProcessResult:
        raise failure

    monkeypatch.setattr(worktree_module, "run_git", fail)

    with caplog.at_level(logging.WARNING, logger=worktree_module.logger.name):
        await prune_worktrees(str(repo))

    assert "Could not prune the worktrees" in caplog.text
