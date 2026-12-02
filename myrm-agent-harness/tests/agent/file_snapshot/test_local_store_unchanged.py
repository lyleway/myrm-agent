"""A workspace that has not changed since the latest snapshot is not copied again.

A snapshot is taken at the start of every turn. Without this, a run of turns that edit nothing would copy the whole
workspace each time and push the restore points that matter out of the twenty the store keeps.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from myrm_agent_harness.agent.file_snapshot import local_store as local_store_module
from myrm_agent_harness.agent.file_snapshot.local_store import LocalFileSnapshotStore
from myrm_agent_harness.agent.file_snapshot.local_store_files import FileState, RecordedFile
from myrm_agent_harness.agent.file_snapshot.types import SnapshotTrigger

# Far enough before any snapshot to be outside the window in which a timestamp is not trusted; whole seconds, so the
# value read back from the file system equals the value set.
_SETTLED = float(int(time.time()) - 3600)


@pytest.fixture
def store(tmp_path: Path) -> LocalFileSnapshotStore:
    return LocalFileSnapshotStore(storage_path=tmp_path / "local_snapshots")


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """A workspace whose files were last written long before the test took its first snapshot."""
    ws = tmp_path / "workspace"
    (ws / "docs").mkdir(parents=True)
    for path in (ws / "main.py", ws / "docs" / "readme.txt"):
        path.write_text(f"{path.name}\n")
        os.utime(path, (_SETTLED, _SETTLED))
    return ws


async def _snapshot(
    store: LocalFileSnapshotStore, workspace: Path, trigger: SnapshotTrigger = SnapshotTrigger.MANUAL
) -> str:
    return await store.take_snapshot(str(workspace), trigger, "test")


async def _snapshot_count(store: LocalFileSnapshotStore, workspace: Path) -> int:
    return len(await store.list_snapshots(str(workspace), limit=100))


async def test_a_second_snapshot_of_an_unchanged_workspace_is_the_first(
    store: LocalFileSnapshotStore, workspace: Path
) -> None:
    first = await _snapshot(store, workspace)
    second = await _snapshot(store, workspace, SnapshotTrigger.EXECUTE_TERMINAL)

    assert second == first
    assert await _snapshot_count(store, workspace) == 1


def _edit(workspace: Path) -> None:
    (workspace / "main.py").write_text("print('changed')\n")


def _add(workspace: Path) -> None:
    (workspace / "docs" / "new.txt").write_text("new\n")


def _delete(workspace: Path) -> None:
    (workspace / "docs" / "readme.txt").unlink()


@pytest.mark.parametrize("change", [_edit, _add, _delete], ids=["edit", "add", "delete"])
async def test_a_change_makes_a_new_snapshot(
    store: LocalFileSnapshotStore, workspace: Path, change: Callable[[Path], None]
) -> None:
    first = await _snapshot(store, workspace)
    change(workspace)

    second = await _snapshot(store, workspace)

    assert second != first
    assert await _snapshot_count(store, workspace) == 2


async def test_the_workspace_as_it_was_after_a_change_is_unchanged_afterwards(
    store: LocalFileSnapshotStore, workspace: Path
) -> None:
    await _snapshot(store, workspace)
    _edit(workspace)
    os.utime(workspace / "main.py", (_SETTLED + 60, _SETTLED + 60))
    second = await _snapshot(store, workspace)

    third = await _snapshot(store, workspace)

    assert third == second
    assert await _snapshot_count(store, workspace) == 2


async def test_a_file_written_just_before_the_snapshot_is_copied_again_at_the_next_one(
    store: LocalFileSnapshotStore, workspace: Path
) -> None:
    """The write may have raced the copy and left the same size and the same stamp, so the next snapshot looks again."""
    _edit(workspace)
    first = await _snapshot(store, workspace)

    second = await _snapshot(store, workspace)

    assert second != first


async def test_the_manifest_records_the_size_mtime_and_ctime_of_each_file(
    store: LocalFileSnapshotStore, workspace: Path
) -> None:
    snapshot_id = await _snapshot(store, workspace)

    snap_dir = store._find_snapshot_dir(snapshot_id)
    assert snap_dir is not None
    recorded = json.loads((snap_dir / "manifest.json").read_text())["files"]
    assert recorded["main.py"] == {
        "size": len("main.py\n"),
        "mtime": _SETTLED,
        "ctime_ns": (workspace / "main.py").stat().st_ctime_ns,
    }


@pytest.mark.skipif(
    sys.platform == "win32", reason="CPython reports the creation time as ctime there; a rewrite keeps it"
)
async def test_a_rewrite_that_keeps_the_size_and_the_mtime_makes_a_new_snapshot(
    store: LocalFileSnapshotStore, workspace: Path
) -> None:
    """``rsync -t``, ``cp -p`` and editors that keep the mtime put the old size and mtime back; the ctime still moves."""
    first = await _snapshot(store, workspace)
    await asyncio.sleep(0.05)  # a rewrite inside the file system's timestamp tick would keep the ctime too
    main = workspace / "main.py"
    main.write_text("MAIN.PY\n")  # as long as "main.py\n"
    os.utime(main, (_SETTLED, _SETTLED))

    second = await _snapshot(store, workspace)

    assert second != first
    snap_dir = store._find_snapshot_dir(second)
    assert snap_dir is not None
    assert (snap_dir / "files" / "main.py").read_text() == "MAIN.PY\n"


async def test_a_manifest_without_ctime_is_copied_once_more_and_trusted_afterwards(
    store: LocalFileSnapshotStore, workspace: Path
) -> None:
    first = await _snapshot(store, workspace)
    snap_dir = store._find_snapshot_dir(first)
    assert snap_dir is not None
    manifest = json.loads((snap_dir / "manifest.json").read_text())
    for recorded in manifest["files"].values():
        del recorded["ctime_ns"]
    (snap_dir / "manifest.json").write_text(json.dumps(manifest))

    second = await _snapshot(store, workspace)
    third = await _snapshot(store, workspace)

    assert second != first
    assert third == second


async def test_a_write_between_the_scan_and_the_copy_shows_as_a_change_afterwards(
    store: LocalFileSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The manifest keeps what the scan saw, so a file rewritten while the snapshot is copied reads as changed."""
    copy_in = local_store_module.copy_in

    def copy_then_rewrite(source: Path, files_dir: Path, scanned: Mapping[str, FileState]) -> dict[str, RecordedFile]:
        recorded = copy_in(source, files_dir, scanned)
        (source / "main.py").write_text("print('written while the snapshot was being copied')\n")
        os.utime(source / "main.py", (_SETTLED, _SETTLED))
        return recorded

    monkeypatch.setattr(local_store_module, "copy_in", copy_then_rewrite)
    first = await _snapshot(store, workspace)
    monkeypatch.setattr(local_store_module, "copy_in", copy_in)

    second = await _snapshot(store, workspace)

    assert second != first


async def test_an_unreadable_latest_manifest_means_a_new_snapshot(
    store: LocalFileSnapshotStore, workspace: Path
) -> None:
    first = await _snapshot(store, workspace)
    snap_dir = store._find_snapshot_dir(first)
    assert snap_dir is not None
    (snap_dir / "manifest.json").write_text("{invalid json")

    second = await _snapshot(store, workspace)

    assert second != first


async def test_a_workspace_without_snapshots_gets_one(store: LocalFileSnapshotStore, workspace: Path) -> None:
    assert await _snapshot_count(store, workspace) == 0

    snapshot_id = await _snapshot(store, workspace)

    assert snapshot_id.startswith("fs_")
    assert await _snapshot_count(store, workspace) == 1


async def test_a_restore_of_an_unchanged_workspace_adds_no_pre_rollback_copy(
    store: LocalFileSnapshotStore, workspace: Path
) -> None:
    snapshot_id = await _snapshot(store, workspace)

    result = await store.restore(snapshot_id)

    assert result.success
    assert result.pre_rollback_snapshot_id == snapshot_id
    assert await _snapshot_count(store, workspace) == 1


async def test_a_restore_after_an_edit_keeps_the_edit_as_a_pre_rollback_snapshot(
    store: LocalFileSnapshotStore, workspace: Path
) -> None:
    snapshot_id = await _snapshot(store, workspace)
    _edit(workspace)

    result = await store.restore(snapshot_id)

    assert result.pre_rollback_snapshot_id not in (None, snapshot_id)
    assert await _snapshot_count(store, workspace) == 2
