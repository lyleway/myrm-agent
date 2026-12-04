"""Staging a workspace into the shadow git store's index: what git cannot read costs its own entry only.

A plain ``git add --all`` stops with exit 128 at the first entry it cannot open, an unreadable file or a nested
repository without a commit, and stages nothing. The store stages with ``--ignore-errors``, where exit 1 means entries
were left out and every other failure, a locked index or a full disk, is still a failure.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from myrm_agent_harness.agent.file_snapshot.shadow_git_format import project_hash
from myrm_agent_harness.agent.file_snapshot.shadow_git_store import GitCommandError, ShadowGitSnapshotStore
from myrm_agent_harness.agent.file_snapshot.types import SnapshotTrigger

_KEPT = {"hello.py", "sub/data.txt"}


async def _tree(store: ShadowGitSnapshotStore, snapshot_id: str) -> set[str]:
    listed = await store._run_cmd("git", "ls-tree", "-r", "--name-only", snapshot_id, env=store._bare_env())
    return set(listed.split())


@pytest.fixture
def unreadable_file(workspace: Path) -> Iterator[Path]:
    """A file in the workspace that the current user cannot open."""
    path = workspace / "private_notes.txt"
    path.write_text("not for git\n")
    path.chmod(0)
    if os.access(path, os.R_OK):
        path.chmod(0o600)
        pytest.skip("the current user reads files regardless of their mode")
    yield path
    path.chmod(0o600)


@pytest.fixture
def nested_repository(workspace: Path) -> Path:
    """A git repository inside the workspace that has no commit yet: ``git add`` has no commit to record for it."""
    nested = workspace / "vendor" / "lib"
    nested.mkdir(parents=True)
    (nested / "lib.py").write_text("x = 1\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(["git", "init", "-q", str(nested)], check=True, env=env, capture_output=True)
    return nested


async def test_an_unreadable_file_costs_its_own_entry_and_not_the_snapshot(
    store: ShadowGitSnapshotStore, workspace: Path, unreadable_file: Path
) -> None:
    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "with an unreadable file")

    assert await _tree(store, snapshot_id) == _KEPT


async def test_a_nested_repository_without_a_commit_costs_its_own_entry_and_not_the_snapshot(
    store: ShadowGitSnapshotStore, workspace: Path, nested_repository: Path
) -> None:
    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "with a nested repository")

    assert await _tree(store, snapshot_id) == _KEPT


async def test_a_diff_stages_the_workspace_the_same_way(
    store: ShadowGitSnapshotStore, workspace: Path, unreadable_file: Path
) -> None:
    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")
    (workspace / "hello.py").write_text("changed\n")

    diff = await store.diff(snapshot_id)

    assert [(c.path, c.change_type) for c in diff.changes] == [("hello.py", "modified")]


async def test_a_locked_index_still_fails_the_snapshot(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "first")
    index = store._project_index(project_hash(str(workspace.resolve())))
    index.with_name(f"{index.name}.lock").write_text("")
    (workspace / "hello.py").write_text("changed\n")

    with pytest.raises(GitCommandError) as failed:
        await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "second")

    assert failed.value.returncode == 128


async def test_the_workspace_is_staged_with_ignore_errors(
    store: ShadowGitSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged: list[tuple[str, ...]] = []
    real_run = store._run_cmd

    async def recording(*args: str, env: dict[str, str] | None = None, stdin_data: bytes | None = None) -> str:
        if args[:2] == ("git", "add"):
            staged.append(args)
        return await real_run(*args, env=env, stdin_data=stdin_data)

    monkeypatch.setattr(store, "_run_cmd", recording)
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")

    assert staged == [("git", "add", "--all", "--ignore-errors")]


@pytest.mark.parametrize("code", [2, 128, 129])
async def test_every_exit_code_but_1_is_a_failure(
    store: ShadowGitSnapshotStore, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    async def fail(*args: str, env: dict[str, str] | None = None, stdin_data: bytes | None = None) -> str:
        raise GitCommandError(args, code, "fatal: index.lock exists")

    monkeypatch.setattr(store, "_run_cmd", fail)

    with pytest.raises(GitCommandError) as failed:
        await store._stage_workspace({}, "/work/space")

    assert failed.value.returncode == code


async def test_exit_code_1_reads_as_skipped_entries(
    store: ShadowGitSnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def skipped(*args: str, env: dict[str, str] | None = None, stdin_data: bytes | None = None) -> str:
        raise GitCommandError(args, 1, "error: open(private_notes.txt): Permission denied")

    monkeypatch.setattr(store, "_run_cmd", skipped)

    await store._stage_workspace({}, "/work/space")


async def test_a_failure_that_is_no_git_exit_is_raised_as_it_is(
    store: ShadowGitSnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def cannot_spawn(*args: str, env: dict[str, str] | None = None, stdin_data: bytes | None = None) -> str:
        raise RuntimeError("cannot spawn git")

    monkeypatch.setattr(store, "_run_cmd", cannot_spawn)

    with pytest.raises(RuntimeError, match="cannot spawn git"):
        await store._stage_workspace({}, "/work/space")


async def test_a_failed_git_command_reports_its_exit_code_and_its_message(store: ShadowGitSnapshotStore) -> None:
    await store._ensure_initialized()

    with pytest.raises(GitCommandError) as failed:
        await store._git_in_store("rev-parse", "--verify", "refs/myrm/none")

    assert isinstance(failed.value, RuntimeError)
    assert failed.value.returncode == 128
    assert str(failed.value).startswith("Command git rev-parse --verify refs/myrm/none failed (rc=128)")
