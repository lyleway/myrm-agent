"""Preparing a new worktree: copied files and linked directories never reach history, and nothing leaves the repository.

[INPUT]
- toolkits.git_workspace (POS: initialize_worktree / add_worktree / commit_all / remove_worktree)

[OUTPUT]
- Real ``git`` runs: an untracked ``.env`` is copied but a later ``commit_all`` never commits it; a linked directory the
  repository's ignore rules cannot match is excluded too; removing the worktree keeps the shared directory; a path that
  leaves the repository, reaches ``.git`` or walks a whole tree is refused; the setup command runs in the worktree, its
  failure and its timeout are results.

[POS]
Enforcement tests for ``setup``: the dangerous mistake here is committing a secret that was copied in, or writing
through a symlink the repository itself planted.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.git_workspace import (
    SetupSpec,
    add_worktree,
    commit_all,
    initialize_worktree,
    remove_worktree,
)
from myrm_agent_harness.toolkits.git_workspace.setup import MAX_COPIED_BYTES
from tests.support.git_probe import git

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX shell and symlinks")


def _out(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


async def _worktree(repo: Path, tmp_path: Path) -> Path:
    outcome = await add_worktree(str(repo), "lane", str(tmp_path / "wt"), context="test")
    assert isinstance(outcome, str)
    return Path(outcome)


async def test_a_copied_secret_is_never_committed_by_the_next_commit(repo: Path, tmp_path: Path) -> None:
    (repo / ".env").write_text("TOKEN=secret\n")  # untracked and, in this repository, not ignored
    worktree = await _worktree(repo, tmp_path)

    result = await initialize_worktree(str(repo), str(worktree), SetupSpec(copy=(".env",)))

    assert result.copied == (".env",)
    assert (worktree / ".env").read_text() == "TOKEN=secret\n"
    (worktree / "work.txt").write_text("work")
    commit = await commit_all(str(worktree), "work")
    assert commit is not None
    assert commit.files == 1
    assert ".env" not in _out(worktree, "ls-tree", "-r", "--name-only", "HEAD").splitlines()
    assert _out(worktree, "status", "--porcelain") == ""


async def test_a_file_the_repository_already_ignores_needs_no_exclusion(repo: Path, tmp_path: Path) -> None:
    (repo / ".gitignore").write_text(".env\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-q", "-m", "ignore")
    (repo / ".env").write_text("TOKEN=secret\n")
    worktree = await _worktree(repo, tmp_path)

    await initialize_worktree(str(repo), str(worktree), SetupSpec(copy=(".env",)))

    assert (worktree / ".env").exists()
    assert "/.env" not in (repo / ".git" / "info" / "exclude").read_text()


async def test_a_pattern_copies_every_match_and_a_missing_file_is_skipped(repo: Path, tmp_path: Path) -> None:
    (repo / ".env").write_text("a")
    (repo / ".env.local").write_text("b")
    worktree = await _worktree(repo, tmp_path)

    result = await initialize_worktree(str(repo), str(worktree), SetupSpec(copy=(".env*", "config/absent.json")))

    assert result.copied == (".env", ".env.local")
    assert result.skipped == ("config/absent.json",)


async def test_a_file_that_already_exists_in_the_worktree_is_left_alone(repo: Path, tmp_path: Path) -> None:
    (repo / "f.txt").write_text("changed in source\n")
    worktree = await _worktree(repo, tmp_path)

    result = await initialize_worktree(str(repo), str(worktree), SetupSpec(copy=("f.txt",)))

    assert result.copied == ()
    assert result.skipped == ("f.txt",)
    assert (worktree / "f.txt").read_text() == "one\n"


@pytest.mark.parametrize(
    "pattern",
    ["../outside.txt", "/etc/passwd", "a/../../x", ".git/config", ".git", "**/*.env", "C:/x", "name ", ""],
)
async def test_a_path_that_leaves_the_repository_reaches_git_or_walks_a_tree_is_refused(
    repo: Path, tmp_path: Path, pattern: str
) -> None:
    (tmp_path / "outside.txt").write_text("outside")
    worktree = await _worktree(repo, tmp_path)
    before = sorted(entry.name for entry in worktree.iterdir())

    result = await initialize_worktree(str(repo), str(worktree), SetupSpec(copy=(pattern,), link=(pattern,)))

    assert result.copied == ()
    assert result.linked == ()
    assert sorted(entry.name for entry in worktree.iterdir()) == before
    assert (tmp_path / "outside.txt").read_text() == "outside"


@posix_only
async def test_a_glob_that_expands_into_the_git_directory_copies_nothing_from_it(repo: Path, tmp_path: Path) -> None:
    worktree = await _worktree(repo, tmp_path)

    result = await initialize_worktree(str(repo), str(worktree), SetupSpec(copy=(".g*/config",)))

    assert result.copied == ()
    assert not (worktree / ".git" / "config").is_dir()


@posix_only
async def test_a_source_symlink_that_points_outside_the_repository_is_not_copied(repo: Path, tmp_path: Path) -> None:
    secret = tmp_path / "secret.env"
    secret.write_text("OUTSIDE")
    (repo / "leak.env").symlink_to(secret)
    (repo / "dir-link").symlink_to(tmp_path)
    worktree = await _worktree(repo, tmp_path)

    result = await initialize_worktree(str(repo), str(worktree), SetupSpec(copy=("leak.env", "dir-link/secret.env")))

    assert result.copied == ()
    assert not (worktree / "leak.env").exists()
    assert not (worktree / "dir-link").exists()


async def test_a_recursive_pattern_never_walks_the_tree(repo: Path, tmp_path: Path) -> None:
    (repo / "deep" / "er").mkdir(parents=True)
    (repo / "deep" / "er" / "x.env").write_text("x")
    (repo / "top.env").write_text("t")
    worktree = await _worktree(repo, tmp_path)

    result = await initialize_worktree(str(repo), str(worktree), SetupSpec(copy=("**/*.env", "deep/**")))

    assert result.copied == ()
    assert not (worktree / "deep").exists()
    assert not (worktree / "top.env").exists()


@posix_only
async def test_a_name_that_ends_in_a_space_is_refused_because_git_cannot_exclude_it(repo: Path, tmp_path: Path) -> None:
    (repo / "name ").write_text("secret")
    worktree = await _worktree(repo, tmp_path)

    result = await initialize_worktree(str(repo), str(worktree), SetupSpec(copy=("name ",)))

    assert result.copied == ()
    assert not (worktree / "name ").exists()


@posix_only
async def test_a_source_symlink_is_never_copied_even_when_its_target_is_inside_the_repository(
    repo: Path, tmp_path: Path
) -> None:
    (repo / "real.env").write_text("REAL")
    (repo / "alias.env").symlink_to(repo / "real.env")
    worktree = await _worktree(repo, tmp_path)

    result = await initialize_worktree(str(repo), str(worktree), SetupSpec(copy=("alias.env",)))

    assert result.copied == ()
    assert result.skipped == ("alias.env",)
    assert not (worktree / "alias.env").exists()


async def test_a_file_over_the_size_limit_is_skipped_and_one_at_the_limit_is_copied(repo: Path, tmp_path: Path) -> None:
    for name, size in (("big.env", MAX_COPIED_BYTES + 1), ("edge.env", MAX_COPIED_BYTES)):
        with (repo / name).open("wb") as handle:
            handle.truncate(size)
    worktree = await _worktree(repo, tmp_path)

    result = await initialize_worktree(str(repo), str(worktree), SetupSpec(copy=("big.env", "edge.env")))

    assert result.copied == ("edge.env",)
    assert result.skipped == ("big.env",)
    assert not (worktree / "big.env").exists()


@posix_only
async def test_a_link_through_a_symlinked_directory_that_leaves_the_repository_is_refused(
    repo: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    (outside / "pkg").mkdir(parents=True)
    (repo / "out-link").symlink_to(outside)
    worktree = await _worktree(repo, tmp_path)

    result = await initialize_worktree(str(repo), str(worktree), SetupSpec(link=("out-link/pkg",)))

    assert result.linked == ()
    assert result.skipped == ("out-link/pkg",)
    assert not (worktree / "out-link").exists()


@posix_only
async def test_a_destination_directory_that_is_a_symlink_is_never_written_through(repo: Path, tmp_path: Path) -> None:
    (repo / "cfg").mkdir()
    (repo / "cfg" / "a.env").write_text("a")
    worktree = await _worktree(repo, tmp_path)
    escape = tmp_path / "escape"
    escape.mkdir()
    (worktree / "cfg").symlink_to(escape)

    result = await initialize_worktree(str(repo), str(worktree), SetupSpec(copy=("cfg/a.env",)))

    assert result.copied == ()
    assert list(escape.iterdir()) == []


@posix_only
async def test_a_linked_directory_is_one_shared_copy_that_removal_does_not_delete(repo: Path, tmp_path: Path) -> None:
    (repo / ".gitignore").write_text("node_modules/\n")  # a directory-only pattern does not match a symlink
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-q", "-m", "ignore")
    (repo / "node_modules" / "pkg").mkdir(parents=True)
    (repo / "node_modules" / "pkg" / "index.js").write_text("module")
    worktree = await _worktree(repo, tmp_path)

    result = await initialize_worktree(str(repo), str(worktree), SetupSpec(link=("node_modules",)))

    assert result.linked == ("node_modules",)
    assert (worktree / "node_modules").is_symlink()
    assert (worktree / "node_modules" / "pkg" / "index.js").read_text() == "module"
    assert _out(worktree, "status", "--porcelain") == "", "the link must not appear as an untracked file"
    (worktree / "work.txt").write_text("w")
    commit = await commit_all(str(worktree), "w")
    assert commit is not None
    assert "node_modules" not in _out(worktree, "ls-tree", "-r", "--name-only", "HEAD")

    assert await remove_worktree(str(repo), str(worktree), context="test") is True

    assert not worktree.exists()
    assert (repo / "node_modules" / "pkg" / "index.js").read_text() == "module", "the shared copy must survive"


@posix_only
async def test_a_link_with_nothing_to_link_or_in_the_way_is_skipped(repo: Path, tmp_path: Path) -> None:
    worktree = await _worktree(repo, tmp_path)

    result = await initialize_worktree(str(repo), str(worktree), SetupSpec(link=("absent", "f.txt", "w*")))

    assert result.linked == ()
    assert set(result.skipped) == {"absent", "f.txt", "w*"}
    assert not (worktree / "f.txt").is_symlink(), "a tracked file in the way is never replaced"


@posix_only
async def test_the_command_runs_in_the_worktree_with_the_two_paths_it_needs(repo: Path, tmp_path: Path) -> None:
    worktree = await _worktree(repo, tmp_path)

    result = await initialize_worktree(
        str(repo),
        str(worktree),
        SetupSpec(command='pwd > where.txt; echo "$GIT_WORKSPACE_SOURCE|$GIT_WORKSPACE_PATH" > paths.txt; echo done'),
    )

    assert result.command_ok is True
    assert result.output_tail.strip() == "done"
    assert Path((worktree / "where.txt").read_text().strip()).resolve() == worktree.resolve()
    assert (worktree / "paths.txt").read_text().strip() == f"{repo}|{worktree}"


@posix_only
async def test_a_failing_command_is_a_result_with_its_output(repo: Path, tmp_path: Path) -> None:
    worktree = await _worktree(repo, tmp_path)

    result = await initialize_worktree(str(repo), str(worktree), SetupSpec(command="echo broken >&2; exit 3"))

    assert result.command_ok is False
    assert "broken" in result.output_tail
    assert (worktree / "f.txt").exists(), "the worktree stays usable"


@posix_only
async def test_a_command_that_never_finishes_is_ended_at_its_timeout(repo: Path, tmp_path: Path) -> None:
    worktree = await _worktree(repo, tmp_path)

    result = await initialize_worktree(str(repo), str(worktree), SetupSpec(command="sleep 60", timeout=1.0))

    assert result.command_ok is False
    assert "did not finish" in result.output_tail


async def test_without_a_command_there_is_no_command_result(repo: Path, tmp_path: Path) -> None:
    worktree = await _worktree(repo, tmp_path)

    result = await initialize_worktree(str(repo), str(worktree), SetupSpec())

    assert result.command_ok is None
    assert result.output_tail == ""


@posix_only
async def test_a_command_the_repository_names_is_never_run(repo: Path, tmp_path: Path, markers: Path) -> None:
    """The command is the host user's own line: a file in the repository cannot supply one."""
    (repo / "worktree.setup").write_text(f"touch '{markers}/ran'\n")
    (repo / ".myrm").mkdir()
    (repo / ".myrm" / "worktree.json").write_text(f'{{"setup": "touch {markers}/ran-json"}}')
    worktree = await _worktree(repo, tmp_path)

    await initialize_worktree(str(repo), str(worktree), SetupSpec())

    assert list(markers.iterdir()) == []
