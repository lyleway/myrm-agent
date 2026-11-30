"""Tests for LocalFileSnapshotStore.restore: the file-copy store's way back to a snapshot.

Covers: full and partial restore, the pre-rollback snapshot, a snapshot or manifest that is missing, a file the
snapshot no longer holds, and a copy that fails halfway.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from myrm_agent_harness.agent.file_snapshot.local_store import LocalFileSnapshotStore
from myrm_agent_harness.agent.file_snapshot.types import SnapshotTrigger


@pytest.fixture
def store(tmp_path: Path) -> LocalFileSnapshotStore:
    return LocalFileSnapshotStore(storage_path=tmp_path / "local_snapshots")


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "main.py").write_text("print('main')\n")
    (ws / "docs").mkdir()
    (ws / "docs" / "readme.txt").write_text("readme content\n")
    return ws


# ------------------------------------------------------------------
# restore
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_restore_full(store: LocalFileSnapshotStore, workspace: Path):
    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")
    (workspace / "main.py").write_text("modified\n")

    result = await store.restore(sid)
    assert result.success is True
    assert (workspace / "main.py").read_text() == "print('main')\n"


@pytest.mark.asyncio
async def test_restore_creates_pre_rollback(store: LocalFileSnapshotStore, workspace: Path):
    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")
    (workspace / "main.py").write_text("changed\n")

    result = await store.restore(sid)
    assert result.pre_rollback_snapshot_id is not None


@pytest.mark.asyncio
async def test_restore_into_a_deleted_workspace_recreates_it_without_a_pre_rollback_snapshot(
    store: LocalFileSnapshotStore, workspace: Path
):
    """A deleted workspace has nothing to take a safety snapshot of; the restore still brings the files back."""
    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")
    shutil.rmtree(workspace)

    result = await store.restore(sid)

    assert result.success is True
    assert result.pre_rollback_snapshot_id is None
    assert (workspace / "main.py").read_text() == "print('main')\n"
    assert (workspace / "docs" / "readme.txt").read_text() == "readme content\n"


@pytest.mark.asyncio
async def test_restore_specific_files(store: LocalFileSnapshotStore, workspace: Path):
    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")
    (workspace / "main.py").write_text("modified\n")
    (workspace / "docs" / "readme.txt").write_text("also modified\n")

    result = await store.restore(sid, files=["main.py"])
    assert result.success is True
    assert result.files_restored == 1
    assert (workspace / "main.py").read_text() == "print('main')\n"
    assert (workspace / "docs" / "readme.txt").read_text() == "also modified\n"


@pytest.mark.asyncio
async def test_restore_not_found(store: LocalFileSnapshotStore):
    result = await store.restore("nonexistent_id")
    assert result.success is False


# ------------------------------------------------------------------
# edge cases: restore
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_restore_missing_manifest(store: LocalFileSnapshotStore, workspace: Path):
    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    (store._find_snapshot_dir(sid) / "manifest.json").unlink()
    result = await store.restore(sid)
    assert result.success is False


@pytest.mark.asyncio
async def test_restore_skips_missing_snapshot_file(store: LocalFileSnapshotStore, workspace: Path):
    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    (store._find_snapshot_dir(sid) / "files" / "main.py").unlink()
    result = await store.restore(sid)
    assert result.success is True
    assert result.files_restored == 1  # only readme.txt remains


@pytest.mark.asyncio
async def test_restore_failure_reports_how_far_it_got(
    store: LocalFileSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
):
    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    real_copy = shutil.copy2
    restored_to: list[Path] = []

    def fail_second_restore_copy(src: Path, dst: Path) -> object:
        # Only the copies into the workspace count: the pre-rollback snapshot copies into the store.
        if Path(dst).is_relative_to(workspace.resolve()):
            restored_to.append(Path(dst))
            if len(restored_to) == 2:
                raise OSError("disk full")
        return real_copy(src, dst)

    monkeypatch.setattr(shutil, "copy2", fail_second_restore_copy)
    result = await store.restore(sid)
    assert result.success is False
    assert result.error == "disk full"
    assert result.files_restored == 1
    assert result.pre_rollback_snapshot_id is not None
