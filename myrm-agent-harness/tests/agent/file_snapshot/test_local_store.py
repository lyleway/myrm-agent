"""Tests for LocalFileSnapshotStore — file-copy fallback implementation.

Covers: take_snapshot, diff, list_snapshots, delete_snapshot,
        cleanup, DEFAULT_EXCLUDES behavior, large file skipping,
        _default_local_snapshot_path. Restore is covered in test_local_store_restore.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from myrm_agent_harness.agent.file_snapshot.local_store import (
    LocalFileSnapshotStore,
    _default_local_snapshot_path,
)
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
# _default_local_snapshot_path
# ------------------------------------------------------------------


def test_default_path_uses_myrm_data_dir():
    with patch.dict("os.environ", {"MYRM_DATA_DIR": "/data/myrm"}, clear=False):
        p = _default_local_snapshot_path()
    assert p == Path("/data/myrm/file_snapshots/local")


def test_default_path_fallback():
    with patch.dict("os.environ", {}, clear=True):
        p = _default_local_snapshot_path()
        assert p == Path.home() / ".myrm" / "file_snapshots" / "local"


# ------------------------------------------------------------------
# take_snapshot
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_take_snapshot_creates_manifest(store: LocalFileSnapshotStore, workspace: Path):
    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    assert sid.startswith("fs_")

    snap_dir = store._find_snapshot_dir(sid)
    assert snap_dir is not None
    manifest = json.loads((snap_dir / "manifest.json").read_text())
    assert manifest["trigger"] == "manual"
    assert manifest["file_count"] == 2


@pytest.mark.asyncio
async def test_take_snapshot_copies_files(store: LocalFileSnapshotStore, workspace: Path):
    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    snap_dir = store._find_snapshot_dir(sid)
    assert (snap_dir / "files" / "main.py").read_text() == "print('main')\n"
    assert (snap_dir / "files" / "docs" / "readme.txt").read_text() == "readme content\n"


@pytest.mark.asyncio
async def test_take_snapshot_excludes_node_modules(store: LocalFileSnapshotStore, workspace: Path):
    nm = workspace / "node_modules"
    nm.mkdir()
    (nm / "pkg.js").write_text("module\n")

    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    snap_dir = store._find_snapshot_dir(sid)
    assert not (snap_dir / "files" / "node_modules").exists()


@pytest.mark.asyncio
async def test_take_snapshot_skips_large_file(store: LocalFileSnapshotStore, workspace: Path):
    large = workspace / "huge.bin"
    large.write_bytes(b"\x00" * (11 * 1024 * 1024))  # 11 MB

    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    manifest = json.loads((store._find_snapshot_dir(sid) / "manifest.json").read_text())
    assert manifest["file_count"] == 2  # main.py + readme.txt, not huge.bin


# ------------------------------------------------------------------
# list_snapshots
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_snapshots(store: LocalFileSnapshotStore, workspace: Path):
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "first")
    sid2 = await store.take_snapshot(str(workspace), SnapshotTrigger.WRITE_FILE, "second")

    snaps = await store.list_snapshots(str(workspace))
    assert len(snaps) == 2
    assert snaps[0].snapshot_id == sid2  # newest first


@pytest.mark.asyncio
async def test_list_snapshots_empty(store: LocalFileSnapshotStore, tmp_path: Path):
    ws = tmp_path / "empty"
    ws.mkdir()
    snaps = await store.list_snapshots(str(ws))
    assert snaps == []


# ------------------------------------------------------------------
# diff
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_diff_detects_modification(store: LocalFileSnapshotStore, workspace: Path):
    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")
    (workspace / "main.py").write_text("changed\n")

    diff = await store.diff(sid)
    assert diff.total_changes > 0
    changed = [c for c in diff.changes if c.path == "main.py"]
    assert len(changed) == 1
    assert changed[0].change_type == "modified"


@pytest.mark.asyncio
async def test_diff_detects_new_file(store: LocalFileSnapshotStore, workspace: Path):
    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")
    (workspace / "new.txt").write_text("new\n")

    diff = await store.diff(sid)
    added = [c for c in diff.changes if c.change_type == "added"]
    assert any(c.path == "new.txt" for c in added)


@pytest.mark.asyncio
async def test_diff_detects_deleted_file(store: LocalFileSnapshotStore, workspace: Path):
    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")
    (workspace / "main.py").unlink()

    diff = await store.diff(sid)
    deleted = [c for c in diff.changes if c.change_type == "deleted"]
    assert any(c.path == "main.py" for c in deleted)


# ------------------------------------------------------------------
# delete_snapshot
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_snapshot(store: LocalFileSnapshotStore, workspace: Path):
    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    assert await store.delete_snapshot(sid) is True
    assert await store.delete_snapshot(sid) is False


# ------------------------------------------------------------------
# cleanup
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cleanup_removes_old(store: LocalFileSnapshotStore, workspace: Path):
    for i in range(5):
        await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, f"iter-{i}")

    snaps_before = await store.list_snapshots(str(workspace), limit=100)
    assert len(snaps_before) == 5

    deleted = await store.cleanup(str(workspace), max_snapshots=2)
    assert deleted == 3

    snaps_after = await store.list_snapshots(str(workspace), limit=100)
    assert len(snaps_after) == 2


# ------------------------------------------------------------------
# edge cases: missing workspace / metadata / copy failures
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_take_snapshot_missing_workspace(store: LocalFileSnapshotStore, tmp_path: Path):
    sid = await store.take_snapshot(str(tmp_path / "gone"), SnapshotTrigger.MANUAL, "test")
    assert sid.startswith("fs_")


@pytest.mark.asyncio
async def test_take_snapshot_with_metadata(store: LocalFileSnapshotStore, workspace: Path):
    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test", metadata={"source": "unit"})
    manifest = json.loads((store._find_snapshot_dir(sid) / "manifest.json").read_text())
    assert manifest["metadata"] == {"source": "unit"}


@pytest.mark.asyncio
async def test_take_snapshot_skips_unreadable_file(store: LocalFileSnapshotStore, workspace: Path, monkeypatch):
    import shutil

    def fail_copy(src: Path, dst: Path) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr(shutil, "copy2", fail_copy)
    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    manifest = json.loads((store._find_snapshot_dir(sid) / "manifest.json").read_text())
    assert manifest["file_count"] == 0


@pytest.mark.asyncio
async def test_take_snapshot_cleans_partial_on_failure(store: LocalFileSnapshotStore, workspace: Path, monkeypatch):
    import shutil

    def fail_copy(src: Path, dst: Path) -> None:
        raise ValueError("unexpected")

    monkeypatch.setattr(shutil, "copy2", fail_copy)
    with pytest.raises(ValueError):
        await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    assert list(store._workspace_dir(str(workspace)).iterdir()) == []


@pytest.mark.asyncio
async def test_take_snapshot_skips_stat_error(store: LocalFileSnapshotStore, workspace: Path, monkeypatch):
    """A stat() OSError on a file is tolerated and the file is skipped."""
    (workspace / "broken.bin").write_bytes(b"\x00" * 100)
    real_stat = Path.stat

    def fail_stat(self, *, follow_symlinks=True):
        if self.name == "broken.bin":
            raise OSError("stat failed")
        return real_stat(self, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "stat", fail_stat)
    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    manifest = json.loads((store._find_snapshot_dir(sid) / "manifest.json").read_text())
    assert manifest["file_count"] == 2  # main.py + readme.txt, broken.bin skipped


# ------------------------------------------------------------------
# edge cases: diff
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_diff_snapshot_not_found(store: LocalFileSnapshotStore):
    diff = await store.diff("nonexistent_id")
    assert diff.total_changes == 0


@pytest.mark.asyncio
async def test_diff_missing_manifest(store: LocalFileSnapshotStore, workspace: Path):
    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    (store._find_snapshot_dir(sid) / "manifest.json").unlink()
    diff = await store.diff(sid)
    assert diff.total_changes == 0


# ------------------------------------------------------------------
# edge cases: list_snapshots skips malformed entries
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_snapshots_skips_malformed_entries(store: LocalFileSnapshotStore, workspace: Path):
    ws_dir = store._workspace_dir(str(workspace))
    ws_dir.mkdir(parents=True, exist_ok=True)
    (ws_dir / "note.txt").write_text("x")  # file entry, not a dir
    (ws_dir / "no_manifest").mkdir()  # dir without manifest.json
    bad = ws_dir / "bad_manifest"
    bad.mkdir()
    (bad / "manifest.json").write_text("{invalid json")
    assert await store.list_snapshots(str(workspace)) == []


# ------------------------------------------------------------------
# FileSnapshotInfo.to_dict
# ------------------------------------------------------------------


def test_snapshot_info_to_dict():
    from myrm_agent_harness.agent.file_snapshot.types import FileSnapshotInfo

    info = FileSnapshotInfo(
        snapshot_id="snap-1",
        working_dir="/tmp/ws",
        trigger=SnapshotTrigger.MANUAL,
        created_at=123.0,
        file_count=2,
        description="desc",
        metadata={"key": "value"},
    )
    d = info.to_dict()
    assert d["snapshot_id"] == "snap-1"
    assert d["trigger"] == "manual"
    assert d["metadata"] == {"key": "value"}

    no_meta = FileSnapshotInfo(
        snapshot_id="snap-2",
        working_dir="/tmp/ws",
        trigger=SnapshotTrigger.WRITE_FILE,
        created_at=456.0,
        file_count=0,
    )
    d2 = no_meta.to_dict()
    assert "metadata" not in d2


def test_find_snapshot_dir_skips_non_dir_entries(store: LocalFileSnapshotStore):
    """Non-directory entries under storage root are skipped during lookup."""
    (store._storage_path / "stray.txt").write_text("x")
    assert store._find_snapshot_dir("fs_whatever") is None


# ------------------------------------------------------------------
# Credential exclusion
# ------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name",
    [
        ".env",
        ".env.production",
        "secrets.json",
        "app.db",
        "id_rsa",
        "key.pem",
        "config/id_ed25519",
    ],
)
async def test_snapshot_excludes_credential_files(store: LocalFileSnapshotStore, workspace: Path, name: str):
    """A snapshot copies the tree, so a credential in it would be copied out too."""
    target = workspace / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("DB_URL=postgres://real:pw@host/db\n")

    snapshot_id = await store.take_snapshot(working_dir=str(workspace), trigger=SnapshotTrigger.MANUAL)

    files_dir = store._snapshot_dir(str(workspace), snapshot_id) / "files"
    copied = {str(p.relative_to(files_dir)) for p in files_dir.rglob("*") if p.is_file()}
    assert name not in copied
    assert (
        name
        not in json.loads((store._snapshot_dir(str(workspace), snapshot_id) / "manifest.json").read_text())["files"]
    )


@pytest.mark.asyncio
async def test_snapshot_keeps_ordinary_files(store: LocalFileSnapshotStore, workspace: Path):
    snapshot_id = await store.take_snapshot(working_dir=str(workspace), trigger=SnapshotTrigger.MANUAL)
    files_dir = store._snapshot_dir(str(workspace), snapshot_id) / "files"
    copied = {str(p.relative_to(files_dir)) for p in files_dir.rglob("*") if p.is_file()}
    assert {"main.py", "docs/readme.txt"} <= copied


@pytest.mark.asyncio
async def test_diff_does_not_report_credentials_as_added(store: LocalFileSnapshotStore, workspace: Path):
    """A credential is never in the snapshot, so it must not read as a new file."""
    (workspace / ".env").write_text("DB_URL=postgres://real:pw@host/db\n")
    snapshot_id = await store.take_snapshot(working_dir=str(workspace), trigger=SnapshotTrigger.MANUAL)

    diff = await store.diff(snapshot_id)

    assert ".env" not in {c.path for c in diff.changes}
