"""Linked worktrees: created from a start point, isolated from the repository, removed without losing what is shared.

[INPUT]
- toolkits.git_workspace (POS: add_worktree / remove_worktree / worktree_is_dirty / delete_branch / is_valid_branch_name /
  unused_branch_name)

[OUTPUT]
- Real ``git`` runs: a worktree is cut from the start point on its own branch; one repository can have several side by
  side that do not see each other's edits; a branch checked out elsewhere is reported as such; a path git cannot write
  fails cleanly; an unreadable status counts as dirty; a fresh branch name never belongs to a branch that exists, and
  never to one git could not make next to it.

[POS]
Behaviour tests for ``worktree``. Branch-name validation is a table because it is the boundary between a name a person
or an agent typed and an argument git could read as an option.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.git_workspace import (
    ProcessResult,
    WorktreeCreateError,
    WorktreeErrorReason,
    add_worktree,
    attach_branch,
    delete_branch,
    head_only_commits,
    is_valid_branch_name,
    remove_worktree,
    unused_branch_name,
    worktree_is_dirty,
)
from myrm_agent_harness.toolkits.git_workspace import worktree as worktree_module
from tests.support.git_probe import git


def _out(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.mark.parametrize(
    "name",
    ["main", "feature/x", "fix-123", "release/1.0", "a", "team/user/topic", "x@y", "UPPER", "über"],
)
def test_names_git_accepts_are_valid(name: str) -> None:
    assert is_valid_branch_name(name)
    assert (
        subprocess.run(["git", "check-ref-format", "--branch", name], capture_output=True, check=False).returncode == 0
    )


@pytest.mark.parametrize(
    "name",
    [
        "",
        "-x",
        "--upload-pack=evil",
        "a b",
        "a..b",
        "a~1",
        "a^",
        "a:b",
        "a?",
        "a*",
        "a[b",
        "a\\b",
        "/a",
        "a/",
        "a//b",
        "a.",
        "a.lock",
        "x/.hidden",
        "x/y.lock/z",
        "@",
        "a@{b",
        "a\x07b",
        "a\x7fb",
    ],
)
def test_names_that_git_refuses_or_could_read_as_an_option_are_invalid(name: str) -> None:
    assert not is_valid_branch_name(name)


async def test_a_worktree_is_cut_from_the_start_point_on_its_own_branch(repo: Path, tmp_path: Path) -> None:
    first = _out(repo, "rev-parse", "HEAD")
    (repo / "f.txt").write_text("two\n")
    git(repo, "commit", "-q", "-am", "second")
    target = tmp_path / "wt" / "lane"

    outcome = await add_worktree(str(repo), "lane", str(target), context="test", start_point=first)

    assert outcome == str(target)
    assert _out(target, "rev-parse", "--abbrev-ref", "HEAD") == "lane"
    assert _out(target, "rev-parse", "HEAD") == first
    assert (target / "f.txt").read_text() == "one\n"


async def test_worktrees_of_one_repository_do_not_see_each_others_edits(repo: Path, tmp_path: Path) -> None:
    left = await add_worktree(str(repo), "left", str(tmp_path / "left"), context="test")
    right = await add_worktree(str(repo), "right", str(tmp_path / "right"), context="test")
    assert isinstance(left, str)
    assert isinstance(right, str)

    (Path(left) / "only-left.txt").write_text("x")

    assert not (Path(right) / "only-left.txt").exists()
    assert not (repo / "only-left.txt").exists()
    assert await worktree_is_dirty(left) is True
    assert await worktree_is_dirty(right) is False
    assert await worktree_is_dirty(str(repo)) is False


async def test_a_directory_inside_the_repository_is_kept_out_of_its_status(repo: Path) -> None:
    inside = repo / ".worktrees" / "lane"

    outcome = await add_worktree(str(repo), "lane", str(inside), context="test", exclude_dir_name=".worktrees")

    assert outcome == str(inside)
    assert _out(repo, "status", "--porcelain") == ""
    exclude = (repo / ".git" / "info" / "exclude").read_text()
    assert exclude.count("/.worktrees/") == 1


async def test_excluding_the_same_directory_twice_adds_one_line(repo: Path) -> None:
    for name in ("one", "two"):
        await add_worktree(
            str(repo), name, str(repo / ".worktrees" / name), context="test", exclude_dir_name=".worktrees"
        )

    assert (repo / ".git" / "info" / "exclude").read_text().count("/.worktrees/") == 1


async def test_a_branch_that_is_checked_out_elsewhere_is_reported_as_such(repo: Path, tmp_path: Path) -> None:
    await add_worktree(str(repo), "lane", str(tmp_path / "first"), context="test")

    outcome = await add_worktree(str(repo), "lane", str(tmp_path / "second"), context="test")

    assert isinstance(outcome, WorktreeCreateError)
    assert outcome.reason is WorktreeErrorReason.ALREADY_CHECKED_OUT


async def test_a_path_that_exists_is_reported_as_such(repo: Path, tmp_path: Path) -> None:
    taken = tmp_path / "taken"
    taken.mkdir()
    (taken / "file").write_text("x")

    outcome = await add_worktree(str(repo), "lane", str(taken), context="test")

    assert isinstance(outcome, WorktreeCreateError)
    assert outcome.reason is WorktreeErrorReason.PATH_EXISTS


async def test_a_directory_that_is_not_a_repository_is_reported_as_such(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()

    outcome = await add_worktree(str(plain), "lane", str(tmp_path / "wt"), context="test")

    assert isinstance(outcome, WorktreeCreateError)
    assert outcome.reason is WorktreeErrorReason.NOT_GIT_REPO


@pytest.mark.parametrize(
    "branch, start_point",
    [
        ("-bad", "HEAD"),
        ("lane", "--detach"),
        # Options git accepts next to ``-B``: read as the start point they would create the worktree anyway.
        ("lane", "--no-checkout"),
        ("lane", "--lock"),
        ("lane", ""),
        ("a..b", "HEAD"),
    ],
)
async def test_a_name_or_start_point_git_could_read_as_an_option_is_refused(
    repo: Path, tmp_path: Path, branch: str, start_point: str
) -> None:
    target = tmp_path / "wt"

    outcome = await add_worktree(str(repo), branch, str(target), context="test", start_point=start_point)

    assert isinstance(outcome, WorktreeCreateError)
    assert not target.exists()


async def test_removing_a_worktree_removes_its_directory_and_keeps_the_branch(repo: Path, tmp_path: Path) -> None:
    target = tmp_path / "wt"
    await add_worktree(str(repo), "lane", str(target), context="test")

    assert await remove_worktree(str(repo), str(target), context="test") is True

    assert not target.exists()
    assert _out(repo, "branch", "--list", "lane") != ""
    assert _out(repo, "worktree", "list", "--porcelain").count("worktree ") == 1


async def test_removing_a_worktree_that_is_gone_reports_failure_without_raising(repo: Path, tmp_path: Path) -> None:
    assert await remove_worktree(str(repo), str(tmp_path / "never-made"), context="test") is False


async def test_a_status_that_cannot_be_read_counts_as_dirty(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()

    assert await worktree_is_dirty(str(plain)) is True
    assert await worktree_is_dirty(str(tmp_path / "missing")) is True


@pytest.mark.parametrize("merged_only", [False, True])
async def test_a_merged_branch_is_deleted_either_way(repo: Path, merged_only: bool) -> None:
    git(repo, "branch", "done")

    assert await delete_branch(str(repo), "done", merged_only=merged_only) is True
    assert _out(repo, "branch", "--list", "done") == ""


async def test_an_unmerged_branch_survives_a_merged_only_delete_and_not_a_forced_one(repo: Path) -> None:
    git(repo, "checkout", "-q", "-b", "wip")
    (repo / "g.txt").write_text("x")
    git(repo, "add", "g.txt")
    git(repo, "commit", "-q", "-m", "wip")
    git(repo, "checkout", "-q", "main")

    assert await delete_branch(str(repo), "wip", merged_only=True) is False
    assert _out(repo, "branch", "--list", "wip") != ""
    assert await delete_branch(str(repo), "wip") is True
    assert _out(repo, "branch", "--list", "wip") == ""


async def test_a_name_git_could_read_as_an_option_is_never_deleted(repo: Path) -> None:
    assert await delete_branch(str(repo), "-D") is False
    assert await delete_branch(str(repo), "--help") is False


async def test_the_host_sets_how_long_git_may_take_to_check_the_files_out(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    allowed: list[float] = []
    real = worktree_module.run_git

    async def spy(args: tuple[str, ...], *, cwd: str, timeout: float, **kwargs: object) -> object:
        allowed.append(timeout)
        return await real(args, cwd=cwd, timeout=timeout, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(worktree_module, "run_git", spy)

    await add_worktree(str(repo), "lane", str(tmp_path / "wt"), context="test", timeout=123.0)

    assert allowed == [123.0]


async def test_a_branch_name_nobody_has_is_used_as_it_is(repo: Path) -> None:
    assert await unused_branch_name(str(repo), "myrm/chat-1") == "myrm/chat-1"


async def test_a_taken_name_gets_the_first_free_number(repo: Path) -> None:
    git(repo, "branch", "lane")
    git(repo, "branch", "lane-2")

    assert await unused_branch_name(str(repo), "lane") == "lane-3"


async def test_a_name_with_branches_under_it_is_taken_because_git_cannot_hold_both(repo: Path) -> None:
    git(repo, "branch", "lane/part")

    assert await unused_branch_name(str(repo), "lane") == "lane-2"


async def test_a_branch_standing_in_the_way_of_every_name_below_it_is_reported(repo: Path) -> None:
    git(repo, "branch", "myrm")

    with pytest.raises(OSError, match="stands in the way"):
        await unused_branch_name(str(repo), "myrm/chat-1")


async def test_a_branch_that_only_starts_with_the_same_letters_does_not_take_the_name(repo: Path) -> None:
    git(repo, "branch", "lane-extra")

    assert await unused_branch_name(str(repo), "lane") == "lane"


async def test_a_branch_checked_out_in_another_worktree_takes_the_name(repo: Path, tmp_path: Path) -> None:
    await add_worktree(str(repo), "lane", str(tmp_path / "first"), context="test")

    assert await unused_branch_name(str(repo), "lane") == "lane-2"


async def test_the_name_it_returns_never_makes_add_worktree_reset_a_branch(repo: Path, tmp_path: Path) -> None:
    git(repo, "checkout", "-q", "-b", "lane")
    (repo / "f.txt").write_text("work on lane\n")
    git(repo, "commit", "-q", "-am", "work")
    kept = _out(repo, "rev-parse", "lane")
    git(repo, "checkout", "-q", "main")

    name = await unused_branch_name(str(repo), "lane")
    outcome = await add_worktree(str(repo), name, str(tmp_path / "wt"), context="test")

    assert (name, outcome) == ("lane-2", str(tmp_path / "wt"))
    assert _out(repo, "rev-parse", "lane") == kept


@pytest.mark.parametrize("name", ["", "-x", "--detach", "a..b", "a b", "a/"])
async def test_a_name_that_is_not_a_branch_name_is_refused(repo: Path, name: str) -> None:
    with pytest.raises(ValueError):
        await unused_branch_name(str(repo), name)


async def test_branches_that_cannot_be_listed_raise_instead_of_offering_a_name_that_may_reset_one(
    tmp_path: Path,
) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()

    with pytest.raises(OSError, match="could not list the branches"):
        await unused_branch_name(str(plain), "lane")


async def test_a_branch_listing_cut_by_the_output_cap_raises_because_the_name_may_be_in_the_rest(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def cut(*_args: object, **_kwargs: object) -> ProcessResult:
        return ProcessResult([], 0, "refs/heads/main\n", "", truncated=True)

    monkeypatch.setattr(worktree_module, "run_git", cut)

    with pytest.raises(OSError, match="too many branches"):
        await unused_branch_name(str(repo), "lane")


async def test_head_only_commits_counts_unreachable_detached_commits(repo: Path, tmp_path: Path) -> None:
    assert await head_only_commits(str(repo)) == 0
    git(repo, "checkout", "-q", "--detach", "HEAD")
    assert await head_only_commits(str(repo)) == 0

    (repo / "detached.txt").write_text("x\n")
    git(repo, "add", "detached.txt")
    git(repo, "commit", "-q", "-m", "detached commit")
    assert await head_only_commits(str(repo)) == 1
    assert await head_only_commits(str(tmp_path / "missing")) is None


async def test_attach_branch_creates_branch_at_detached_head(repo: Path, tmp_path: Path) -> None:
    git(repo, "checkout", "-q", "--detach", "HEAD")
    (repo / "d.txt").write_text("d\n")
    git(repo, "add", "d.txt")
    git(repo, "commit", "-q", "-m", "detached")
    sha = _out(repo, "rev-parse", "HEAD")

    assert await attach_branch(str(repo), "-bad") is False
    assert await attach_branch(str(tmp_path / "missing"), "rescue") is False
    assert await attach_branch(str(repo), "rescue") is True
    assert _out(repo, "symbolic-ref", "--short", "HEAD") == "rescue"
    assert _out(repo, "rev-parse", "rescue") == sha
    assert await attach_branch(str(repo), "rescue") is False
