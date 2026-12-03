"""Restoring a workspace from a shadow git snapshot and comparing it with a snapshot.

Covers: the full and the per-file restore, the snapshot every restore takes of the state it replaces, the refusals
(an id that is no commit, an unknown commit, a path outside the workspace, a workspace that is gone), and the diff of
added, modified and deleted files with its failure handling.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from myrm_agent_harness.agent.file_snapshot.shadow_git_store import ShadowGitSnapshotStore
from myrm_agent_harness.agent.file_snapshot.types import SnapshotTrigger

_UNKNOWN_COMMIT = "a" * 40


async def test_a_full_restore_brings_back_every_file(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")
    (workspace / "hello.py").write_text("modified\n")
    (workspace / "new_file.txt").write_text("new\n")

    result = await store.restore(snapshot_id)

    assert result.success is True
    assert result.files_restored == 2
    assert (workspace / "hello.py").read_text() == "print('hello')\n"


async def test_a_restore_snapshots_the_state_it_replaces(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")
    (workspace / "hello.py").write_text("changed\n")

    result = await store.restore(snapshot_id)

    assert result.pre_rollback_snapshot_id is not None
    assert (await store.restore(result.pre_rollback_snapshot_id)).success is True
    assert (workspace / "hello.py").read_text() == "changed\n"


async def test_a_restore_goes_on_when_the_pre_rollback_snapshot_fails(
    store: ShadowGitSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")
    (workspace / "hello.py").write_text("changed\n")

    async def fail_take(*args: object, **kwargs: object) -> str:
        raise RuntimeError("pre-rollback failed")

    monkeypatch.setattr(store, "take_snapshot", fail_take)
    result = await store.restore(snapshot_id)

    assert result.success is True
    assert result.pre_rollback_snapshot_id is None


async def test_a_restore_of_chosen_files_leaves_the_others(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")
    (workspace / "hello.py").write_text("modified\n")
    (workspace / "sub" / "data.txt").write_text("also modified\n")

    result = await store.restore(snapshot_id, files=["hello.py"])

    assert result.success is True
    assert result.files_restored == 1
    assert (workspace / "hello.py").read_text() == "print('hello')\n"
    assert (workspace / "sub" / "data.txt").read_text() == "also modified\n"


async def test_a_path_outside_the_workspace_is_not_restored(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")

    result = await store.restore(snapshot_id, files=["../../etc/passwd"])

    assert result.success is False
    assert result.files_restored == 0


@pytest.mark.parametrize("snapshot_id", ["invalid_hash", _UNKNOWN_COMMIT], ids=["no commit id", "unknown commit"])
async def test_a_restore_of_something_that_is_no_snapshot_fails(
    store: ShadowGitSnapshotStore, workspace: Path, snapshot_id: str
) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "x")

    result = await store.restore(snapshot_id)

    assert result.success is False
    assert result.files_restored == 0


async def test_a_restore_into_a_workspace_that_is_gone_fails(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "x")
    shutil.rmtree(workspace)

    result = await store.restore(snapshot_id)

    assert result.success is False
    assert result.error is not None


async def test_a_diff_lists_a_modified_file(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")
    (workspace / "hello.py").write_text("changed\n")

    diff = await store.diff(snapshot_id)

    assert [(c.path, c.change_type) for c in diff.changes] == [("hello.py", "modified")]
    assert diff.total_changes == 1


async def test_a_diff_lists_a_new_file(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")
    (workspace / "brand_new.txt").write_text("new content\n")

    diff = await store.diff(snapshot_id)

    assert [(c.path, c.change_type) for c in diff.changes] == [("brand_new.txt", "added")]


async def test_a_diff_lists_a_deleted_file(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")
    (workspace / "hello.py").unlink()

    diff = await store.diff(snapshot_id)

    assert [(c.path, c.change_type) for c in diff.changes] == [("hello.py", "deleted")]


async def test_a_diff_reports_a_binary_file_without_line_counts(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")
    (workspace / "bin.dat").write_bytes(b"\x00\x01\x02")

    diff = await store.diff(snapshot_id)

    assert [(c.path, c.lines_added, c.lines_deleted) for c in diff.changes] == [("bin.dat", None, None)]


@pytest.mark.parametrize("snapshot_id", ["invalid", "b" * 40], ids=["no commit id", "unknown commit"])
async def test_a_diff_against_something_that_is_no_snapshot_is_empty(
    store: ShadowGitSnapshotStore, workspace: Path, snapshot_id: str
) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "x")

    assert (await store.diff(snapshot_id)).total_changes == 0


async def test_a_git_failure_during_a_diff_gives_an_empty_diff(
    store: ShadowGitSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")
    (workspace / "hello.py").write_text("changed\n")
    real_run = store._run_cmd

    async def fail_add(*args: str, env: dict[str, str] | None = None, stdin_data: bytes | None = None) -> str:
        if args[:2] == ("git", "add"):
            raise RuntimeError("git add failed")
        return await real_run(*args, env=env, stdin_data=stdin_data)

    monkeypatch.setattr(store, "_run_cmd", fail_add)

    assert (await store.diff(snapshot_id)).total_changes == 0
