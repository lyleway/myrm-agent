"""Commits and merges: everything is staged, an author is always found, a failed merge leaves the repository usable.

[INPUT]
- toolkits.git_workspace (POS: commit_all / commit_if_dirty / identity_settings / merge_branch / conflict_files)

[OUTPUT]
- Real ``git`` runs: new, edited and deleted files are committed together; the repository's own author is never
  replaced and a missing one is filled in; no hook of the repository runs; a refused repository or a command out of
  time is a ``DeliveryError`` reason; a conflicting merge is rolled back and names the conflicting files.

[POS]
Behaviour tests for ``commit`` and ``merge``.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.git_workspace import (
    DeliveryError,
    DeliveryFailure,
    GitIdentity,
    add_worktree,
    commit_all,
    commit_if_dirty,
    conflict_files,
    identity_settings,
    merge_branch,
)
from myrm_agent_harness.toolkits.git_workspace import commit as commit_module
from myrm_agent_harness.toolkits.git_workspace.operations import head_branch, unfinished_operation
from tests.support.git_probe import clear, fired, git


def _out(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


def _bare_repo(path: Path) -> Path:
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    (path / "f.txt").write_text("one\n")
    git(path, "add", "f.txt")
    git(path, "-c", "user.name=Setup", "-c", "user.email=setup@example.com", "commit", "-q", "-m", "init")
    return path


async def test_new_edited_and_deleted_files_are_committed_together(repo: Path) -> None:
    (repo / "f.txt").write_text("edited\n")
    (repo / "new.txt").write_text("new\n")
    git(repo, "mv", "f.txt", "moved.txt")

    result = await commit_all(str(repo), "all of it")

    assert result is not None
    assert result.sha == _out(repo, "rev-parse", "HEAD")
    assert result.files == 2
    assert _out(repo, "status", "--porcelain") == ""
    assert _out(repo, "log", "-1", "--format=%s") == "all of it"


async def test_nothing_to_commit_is_none_not_an_error(repo: Path) -> None:
    head = _out(repo, "rev-parse", "HEAD")

    assert await commit_all(str(repo), "empty") is None
    assert _out(repo, "rev-parse", "HEAD") == head


@pytest.mark.parametrize("message", ["", "   ", "\n\t"])
async def test_a_blank_message_is_refused(repo: Path, message: str) -> None:
    (repo / "x.txt").write_text("x")

    with pytest.raises(DeliveryError) as raised:
        await commit_all(str(repo), message)

    assert raised.value.reason is DeliveryFailure.EMPTY_MESSAGE
    assert _out(repo, "status", "--porcelain") == "?? x.txt", "a refused commit must stage nothing"


async def test_a_missing_author_is_filled_in_and_a_configured_one_is_kept(tmp_path: Path) -> None:
    anonymous = _bare_repo(tmp_path / "anonymous")
    (anonymous / "x.txt").write_text("x")
    identity = GitIdentity("Fallback Bot", "bot@example.invalid")

    assert await commit_all(str(anonymous), "by fallback", identity=identity) is not None
    assert _out(anonymous, "log", "-1", "--format=%an <%ae>") == "Fallback Bot <bot@example.invalid>"

    named = _bare_repo(tmp_path / "named")
    git(named, "config", "user.name", "Repo Owner")
    (named / "x.txt").write_text("x")

    assert await commit_all(str(named), "half configured", identity=identity) is not None
    assert _out(named, "log", "-1", "--format=%an <%ae>") == "Repo Owner <bot@example.invalid>"


async def test_identity_settings_lists_only_what_is_missing(tmp_path: Path, global_config: Path) -> None:
    repo = _bare_repo(tmp_path / "r")
    identity = GitIdentity("Bot", "bot@example.invalid")
    assert await identity_settings(str(repo), identity) == ["user.name=Bot", "user.email=bot@example.invalid"]

    global_config.write_text("[user]\n\tname = Global Name\n")
    assert await identity_settings(str(repo), identity) == ["user.email=bot@example.invalid"]

    git(repo, "config", "user.email", "me@example.com")
    assert await identity_settings(str(repo), identity) == []


@pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX shell scripts")
async def test_no_hook_of_the_repository_runs_for_a_commit(repo: Path, markers: Path) -> None:
    hooks = repo / ".git" / "hooks"
    for name in ("pre-commit", "commit-msg", "post-commit"):
        script = hooks / name
        script.write_text(f"#!/bin/sh\ntouch '{markers}/{name}'\n")
        script.chmod(0o755)
    (repo / "control.txt").write_text("c")
    git(repo, "add", "control.txt")
    git(repo, "commit", "-q", "-m", "control")
    assert {"pre-commit", "commit-msg", "post-commit"} <= fired(markers), "the control must show the hooks firing"
    clear(markers)
    (repo / "x.txt").write_text("x")

    assert await commit_all(str(repo), "hardened") is not None

    assert fired(markers) == set()


async def test_a_repository_git_cannot_be_run_in_safely_is_a_reason_not_an_exception(repo: Path) -> None:
    # A repository-local conditional include is the one config shape the helper cannot neutralise key by key.
    git(repo, "config", "includeIf.onbranch:main.path", "/nonexistent/included.config")
    (repo / "x.txt").write_text("x")

    with pytest.raises(DeliveryError) as raised:
        await commit_all(str(repo), "refused")

    assert raised.value.reason is DeliveryFailure.UNSAFE_REPOSITORY
    assert await commit_if_dirty(str(repo), message="refused") is False


async def test_a_command_that_runs_out_of_time_is_a_reason_not_an_exception(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def out_of_time(*_args: object, **_kwargs: object) -> None:
        raise TimeoutError

    monkeypatch.setattr(commit_module, "run_git", out_of_time)

    with pytest.raises(DeliveryError) as raised:
        await commit_all(str(repo), "slow")

    assert raised.value.reason is DeliveryFailure.TIMEOUT
    assert await commit_if_dirty(str(repo), message="slow") is False


async def test_commit_if_dirty_is_true_for_a_clean_tree_and_after_a_commit(repo: Path) -> None:
    assert await commit_if_dirty(str(repo), message="m") is True
    (repo / "x.txt").write_text("x")

    assert await commit_if_dirty(str(repo), message="auto") is True
    assert _out(repo, "status", "--porcelain") == ""
    assert _out(repo, "log", "-1", "--format=%s") == "auto"


async def test_commit_if_dirty_is_false_when_the_edits_could_not_be_committed(tmp_path: Path) -> None:
    assert await commit_if_dirty(str(tmp_path / "missing"), message="m") is False


async def test_a_clean_merge_is_a_merge_commit(repo: Path) -> None:
    git(repo, "checkout", "-q", "-b", "topic")
    (repo / "t.txt").write_text("t")
    git(repo, "add", "t.txt")
    git(repo, "commit", "-q", "-m", "topic")
    git(repo, "checkout", "-q", "main")

    outcome = await merge_branch(str(repo), "topic", "Merge topic")

    assert outcome.merged is True
    assert outcome.conflicts == []
    assert _out(repo, "rev-list", "--parents", "-1", "HEAD").count(" ") == 2, "--no-ff keeps a merge commit"
    assert (repo / "t.txt").exists()


async def test_a_conflicting_merge_names_the_files_and_is_rolled_back(repo: Path) -> None:
    git(repo, "checkout", "-q", "-b", "topic")
    (repo / "f.txt").write_text("topic\n")
    git(repo, "commit", "-q", "-am", "topic")
    git(repo, "checkout", "-q", "main")
    (repo / "f.txt").write_text("main\n")
    git(repo, "commit", "-q", "-am", "main")
    head = _out(repo, "rev-parse", "HEAD")

    outcome = await merge_branch(str(repo), "topic", "Merge topic")

    assert outcome.merged is False
    assert outcome.conflicts == ["f.txt"]
    assert _out(repo, "rev-parse", "HEAD") == head
    assert _out(repo, "status", "--porcelain") == ""
    assert subprocess.run(["git", "-C", str(repo), "rev-parse", "-q", "--verify", "MERGE_HEAD"], check=False).returncode


async def test_conflict_files_is_empty_without_a_merge_in_progress(repo: Path) -> None:
    assert await conflict_files(str(repo)) == []


@pytest.mark.parametrize("branch", ["-x", "--no-ff", "a..b", ""])
async def test_a_branch_name_git_could_read_as_an_option_is_never_merged(repo: Path, branch: str) -> None:
    outcome = await merge_branch(str(repo), branch, "m")

    assert outcome.merged is False
    assert outcome.stderr == "Invalid branch name"


def _create_merge_conflict(repo: Path) -> None:
    git(repo, "checkout", "-q", "-b", "topic")
    (repo / "f.txt").write_text("topic\n")
    git(repo, "commit", "-q", "-am", "topic")
    git(repo, "checkout", "-q", "main")
    (repo / "f.txt").write_text("main\n")
    git(repo, "commit", "-q", "-am", "main")
    subprocess.run(["git", "-C", str(repo), "merge", "topic"], capture_output=True, check=False)


async def test_commit_all_refuses_unresolved_merge_and_preserves_state(repo: Path) -> None:
    _create_merge_conflict(repo)
    merge_head = (repo / ".git" / "MERGE_HEAD").read_text()
    conflicted = (repo / "f.txt").read_text()

    with pytest.raises(DeliveryError) as raised:
        await commit_all(str(repo), "should refuse")

    assert raised.value.reason is DeliveryFailure.UNFINISHED_OPERATION
    assert (repo / ".git" / "MERGE_HEAD").read_text() == merge_head
    assert (repo / "f.txt").read_text() == conflicted


async def test_commit_all_commits_resolved_merge(repo: Path) -> None:
    _create_merge_conflict(repo)
    (repo / "f.txt").write_text("resolved\n")
    git(repo, "add", "f.txt")

    result = await commit_all(str(repo), "resolved merge")

    assert result is not None
    assert _out(repo, "rev-list", "--parents", "-1", "HEAD").count(" ") == 2
    assert (repo / "f.txt").read_text() == "resolved\n"
    assert not (repo / ".git" / "MERGE_HEAD").exists()


@pytest.mark.parametrize("dirty", [False, True])
async def test_commit_all_refuses_detached_head(repo: Path, dirty: bool) -> None:
    git(repo, "checkout", "-q", "--detach", "HEAD")
    if dirty:
        (repo / "extra.txt").write_text("x\n")

    with pytest.raises(DeliveryError) as raised:
        await commit_all(str(repo), "detached")

    assert raised.value.reason is DeliveryFailure.DETACHED_HEAD


async def test_commit_if_dirty_on_detached_head(repo: Path) -> None:
    git(repo, "checkout", "-q", "--detach", "HEAD")
    assert await commit_if_dirty(str(repo), message="m") is True

    (repo / "orphan.txt").write_text("x\n")
    assert await commit_if_dirty(str(repo), message="m") is False
    git(repo, "add", "orphan.txt")
    git(repo, "commit", "-q", "-m", "orphan")
    assert await commit_if_dirty(str(repo), message="m") is False


@pytest.mark.parametrize(
    "marker",
    ["MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "BISECT_LOG"],
)
async def test_operations_detects_head_branch_and_unfinished_markers(
    repo: Path, tmp_path: Path, marker: str
) -> None:
    assert await head_branch(str(repo)) == "main"
    assert await unfinished_operation(str(repo)) is None

    wt = await add_worktree(str(repo), "lane", str(tmp_path / "wt"), context="test")
    assert isinstance(wt, str)
    git_dir = Path(_out(Path(wt), "rev-parse", "--path-format=absolute", "--git-dir"))
    target = git_dir / marker
    if marker.startswith("rebase-"):
        target.mkdir()
    else:
        target.write_text("marker\n")
    assert await unfinished_operation(wt) == marker
    assert await head_branch(wt) == "lane"

    git(Path(wt), "checkout", "-q", "--detach", "HEAD")
    assert await head_branch(wt) is None
    assert await head_branch(str(tmp_path / "missing")) is None
    assert await unfinished_operation(str(tmp_path / "missing")) is None
