"""What the file-copy store does with a workspace entry that is not a plain, readable file.

A symbolic link points anywhere: its target may be a credential outside the workspace. A snapshot must not copy the
target into snapshot storage, and a restore must not write the recorded file through a link into the target. A socket,
a pipe or an unreadable file cannot be copied at all; if a scan counted one, the stored tree would never match the scan
again and every turn would copy the whole workspace anew.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from myrm_agent_harness.agent.file_snapshot import local_store as local_store_module
from myrm_agent_harness.agent.file_snapshot.local_store import LocalFileSnapshotStore
from myrm_agent_harness.agent.file_snapshot.local_store_files import FileState, copy_back, scan_workspace
from myrm_agent_harness.agent.file_snapshot.types import SnapshotTrigger

# Far enough before any snapshot to be outside the window in which a timestamp is not trusted; whole seconds, so the
# value read back from the file system equals the value set.
_SETTLED = float(int(time.time()) - 3600)
_SECRET = "OUTSIDE-SECRET\n"
_VICTIM = "VICTIM-ORIGINAL\n"
_HELD = {"main.py", os.path.join("docs", "readme.txt")}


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


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    """A directory beside the workspace: a credential a link can point at and a file a restore must not touch."""
    directory = tmp_path / "outside"
    directory.mkdir()
    (directory / "secret.txt").write_text(_SECRET)
    (directory / "victim.txt").write_text(_VICTIM)
    return directory


def _link(path: Path, target: Path) -> None:
    try:
        path.symlink_to(target, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are not available")


def _pipe(path: Path) -> None:
    try:
        os.mkfifo(path)
    except (AttributeError, OSError):
        pytest.skip("named pipes are not available")


def _socket(path: Path) -> None:
    """Leave a Unix socket at ``path``; bound by name from its directory, as a full test path exceeds the length limit."""
    if not hasattr(socket, "AF_UNIX"):
        pytest.skip("Unix sockets are not available")
    previous = Path.cwd()
    os.chdir(path.parent)
    try:
        with socket.socket(socket.AF_UNIX) as bound:
            bound.bind(path.name)
    finally:
        os.chdir(previous)


def _unreadable(path: Path) -> None:
    path.write_text("locked\n")
    path.chmod(0)
    if os.access(path, os.R_OK):
        path.chmod(0o600)
        pytest.skip("the process reads files whatever their mode")


_ENTRIES: dict[str, Callable[[Path, Path], None]] = {
    "link to a file outside": lambda ws, outside: _link(ws / "leak.txt", outside / "secret.txt"),
    "link to a directory outside": lambda ws, outside: _link(ws / "leak_dir", outside),
    "link to a file inside": lambda ws, _outside: _link(ws / "alias.py", ws / "main.py"),
    "dangling link": lambda ws, _outside: _link(ws / "dangling", ws / "missing"),
    "named pipe": lambda ws, _outside: _pipe(ws / "events.pipe"),
    "unix socket": lambda ws, _outside: _socket(ws / "agent.sock"),
    "unreadable file": lambda ws, _outside: _unreadable(ws / "locked.txt"),
}


async def _snapshot(store: LocalFileSnapshotStore, workspace: Path) -> str:
    return await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")


def _snapshot_dir(store: LocalFileSnapshotStore, snapshot_id: str) -> Path:
    snap_dir = store._find_snapshot_dir(snapshot_id)
    assert snap_dir is not None
    return snap_dir


def _recorded(store: LocalFileSnapshotStore, snapshot_id: str) -> set[str]:
    return set(json.loads((_snapshot_dir(store, snapshot_id) / "manifest.json").read_text())["files"])


def _stored_text(store: LocalFileSnapshotStore, snapshot_id: str) -> str:
    """Everything a snapshot keeps on disk, as one string to search for a leaked file."""
    files = (path for path in _snapshot_dir(store, snapshot_id).rglob("*") if path.is_file())
    return "".join(path.read_text(errors="replace") for path in files)


@pytest.mark.parametrize("kind", _ENTRIES)
def test_a_scan_holds_only_plain_readable_files(workspace: Path, outside: Path, kind: str) -> None:
    _ENTRIES[kind](workspace, outside)

    assert set(scan_workspace(workspace)) == _HELD


def test_a_scan_holds_a_file_only_its_owner_may_read(workspace: Path) -> None:
    """The mode alone does not decide for such a file: the kernel is asked, and the owner reads it."""
    private = workspace / "private.txt"
    private.write_text("private\n")
    private.chmod(0o600)

    assert set(scan_workspace(workspace)) == _HELD | {"private.txt"}


@pytest.mark.parametrize("kind", _ENTRIES)
async def test_a_workspace_holding_such_an_entry_is_snapshotted_once(
    store: LocalFileSnapshotStore, workspace: Path, outside: Path, kind: str
) -> None:
    """Whatever the scan counted that the copy then left out would make every later snapshot differ from the last."""
    _ENTRIES[kind](workspace, outside)

    first = await _snapshot(store, workspace)
    second = await _snapshot(store, workspace)

    assert second == first
    assert len(await store.list_snapshots(str(workspace), limit=100)) == 1


async def test_a_snapshot_never_holds_what_a_link_points_to(
    store: LocalFileSnapshotStore, workspace: Path, outside: Path
) -> None:
    _link(workspace / "leak.txt", outside / "secret.txt")
    _link(workspace / "leak_dir", outside)

    snapshot_id = await _snapshot(store, workspace)

    assert _recorded(store, snapshot_id) == _HELD
    assert _SECRET not in _stored_text(store, snapshot_id)


async def test_a_file_that_turns_into_a_link_after_the_scan_is_not_copied(
    store: LocalFileSnapshotStore, workspace: Path, outside: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The copy runs long after the scan on a large workspace, and the agent may run meanwhile."""
    real_scan = local_store_module.scan_workspace

    def scan_then_swap(directory: Path, max_files: int | None = None) -> dict[str, FileState]:
        found = real_scan(directory, max_files)
        (directory / "main.py").unlink()
        _link(directory / "main.py", outside / "secret.txt")
        return found

    monkeypatch.setattr(local_store_module, "scan_workspace", scan_then_swap)

    snapshot_id = await _snapshot(store, workspace)

    assert _recorded(store, snapshot_id) == _HELD - {"main.py"}
    assert _SECRET not in _stored_text(store, snapshot_id)


async def test_a_directory_that_turns_into_a_link_after_the_scan_is_not_copied_through(
    store: LocalFileSnapshotStore, workspace: Path, outside: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A link on the way to a scanned file redirects its copy as well as a link at the file does."""
    (outside / "readme.txt").write_text(_SECRET)
    real_scan = local_store_module.scan_workspace

    def scan_then_swap(directory: Path, max_files: int | None = None) -> dict[str, FileState]:
        found = real_scan(directory, max_files)
        shutil.rmtree(directory / "docs")
        _link(directory / "docs", outside)
        return found

    monkeypatch.setattr(local_store_module, "scan_workspace", scan_then_swap)

    snapshot_id = await _snapshot(store, workspace)

    assert _recorded(store, snapshot_id) == _HELD - {os.path.join("docs", "readme.txt")}
    assert _SECRET not in _stored_text(store, snapshot_id)


async def test_a_restore_replaces_a_link_standing_where_a_file_was_recorded(
    store: LocalFileSnapshotStore, workspace: Path, outside: Path
) -> None:
    snapshot_id = await _snapshot(store, workspace)
    (workspace / "main.py").unlink()
    _link(workspace / "main.py", outside / "victim.txt")

    result = await store.restore(snapshot_id)

    assert result.success
    assert not (workspace / "main.py").is_symlink()
    assert (workspace / "main.py").read_text() == "main.py\n"
    assert (outside / "victim.txt").read_text() == _VICTIM


async def test_a_restore_replaces_a_link_standing_where_a_directory_was_recorded(
    store: LocalFileSnapshotStore, workspace: Path, outside: Path
) -> None:
    snapshot_id = await _snapshot(store, workspace)
    shutil.rmtree(workspace / "docs")
    _link(workspace / "docs", outside)

    result = await store.restore(snapshot_id)

    assert result.success
    assert not (workspace / "docs").is_symlink()
    assert (workspace / "docs" / "readme.txt").read_text() == "readme.txt\n"
    assert sorted(path.name for path in outside.iterdir()) == ["secret.txt", "victim.txt"]


async def test_a_restore_leaves_a_link_that_is_in_no_recorded_path_alone(
    store: LocalFileSnapshotStore, workspace: Path
) -> None:
    snapshot_id = await _snapshot(store, workspace)
    _link(workspace / "shortcut", workspace / "main.py")
    (workspace / "main.py").write_text("edited\n")

    result = await store.restore(snapshot_id)

    assert result.success
    assert (workspace / "shortcut").is_symlink()
    assert (workspace / "main.py").read_text() == "main.py\n"


def test_copy_back_leaves_a_link_alone_when_the_snapshot_holds_no_file_for_it(tmp_path: Path, outside: Path) -> None:
    """A link is removed only to make room for a file that is then restored."""
    files_dir = tmp_path / "snapshot_files"
    files_dir.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _link(workspace / "gone.txt", outside / "victim.txt")

    assert copy_back(files_dir, str(workspace), ["gone.txt"]) == (0, None)

    assert (workspace / "gone.txt").is_symlink()


@pytest.mark.parametrize("leaves_by", ["a parent reference", "an absolute path"])
def test_copy_back_refuses_a_path_that_leaves_the_workspace(tmp_path: Path, outside: Path, leaves_by: str) -> None:
    """Removing links must not be steerable to a link outside the workspace by a path in a manifest."""
    files_dir = tmp_path / "snapshot_files"
    files_dir.mkdir()
    (files_dir / "ok.txt").write_text("ok")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    victim = outside / "victim.txt"
    escaping = "../outside/victim.txt" if leaves_by == "a parent reference" else str(victim)

    restored, error = copy_back(files_dir, str(workspace), ["ok.txt", escaping])

    assert (restored, error) == (1, f"Snapshot path leaves the workspace: {escaping}")
    assert victim.read_text() == _VICTIM


async def test_a_diff_reads_a_file_replaced_by_a_link_as_modified(
    store: LocalFileSnapshotStore, workspace: Path, outside: Path
) -> None:
    """The link's target is older than the recorded file: judged by the target, the path would read as unchanged."""
    snapshot_id = await _snapshot(store, workspace)
    os.utime(outside / "victim.txt", (_SETTLED - 100, _SETTLED - 100))
    (workspace / "main.py").unlink()
    _link(workspace / "main.py", outside / "victim.txt")

    diff = await store.diff(snapshot_id)

    assert [(change.path, change.change_type) for change in diff.changes] == [("main.py", "modified")]
