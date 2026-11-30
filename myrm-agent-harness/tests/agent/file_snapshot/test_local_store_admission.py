"""A workspace the file-copy store refuses to snapshot: missing, the filesystem root or home directory, too large.

A snapshot is a full copy of the workspace. Copying the root or the home directory would carry every file of the
machine or the user into snapshot storage, and answering for a workspace that is not there with the id of a snapshot
that was never written would hand every restore a point it cannot go back to.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from myrm_agent_harness.agent.file_snapshot import local_store as local_store_module
from myrm_agent_harness.agent.file_snapshot.local_store import LocalFileSnapshotStore
from myrm_agent_harness.agent.file_snapshot.local_store_files import (
    MAX_FILE_SIZE,
    resolve_workspace,
    scan_workspace,
)
from myrm_agent_harness.agent.file_snapshot.types import SnapshotTrigger


@pytest.fixture
def store(tmp_path: Path) -> LocalFileSnapshotStore:
    return LocalFileSnapshotStore(storage_path=tmp_path / "local_snapshots")


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    (ws / "docs").mkdir(parents=True)
    (ws / "main.py").write_text("print('main')\n")
    (ws / "docs" / "readme.txt").write_text("readme content\n")
    return ws


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home directory holding a file, so a snapshot of it that went through would copy something."""
    home_dir = tmp_path / "home"
    home_dir.mkdir()
    (home_dir / "notes.txt").write_text("private\n")
    monkeypatch.setenv("HOME", str(home_dir))
    return home_dir


def test_a_workspace_resolves_to_its_directory(workspace: Path) -> None:
    assert resolve_workspace(str(workspace / "docs" / "..")) == workspace.resolve()


@pytest.mark.parametrize("name", ["gone", "main.py"], ids=["missing", "a file"])
def test_a_path_that_is_no_directory_is_refused(workspace: Path, name: str) -> None:
    with pytest.raises(ValueError, match="does not exist"):
        resolve_workspace(str(workspace / name))


def test_the_filesystem_root_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="root or home"):
        resolve_workspace(tmp_path.anchor)


def test_the_home_directory_is_refused_under_any_spelling(home: Path) -> None:
    for spelling in (str(home), "~", str(home / "..") + "/" + home.name):
        with pytest.raises(ValueError, match="root or home"):
            resolve_workspace(spelling)


def test_a_directory_inside_the_home_directory_is_admitted(home: Path) -> None:
    project = home / "project"
    project.mkdir()

    assert resolve_workspace(str(project)) == project.resolve()


def test_a_user_without_a_home_directory_still_gets_snapshots(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_home(cls: type[Path]) -> Path:
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(Path, "home", classmethod(no_home))

    assert resolve_workspace(str(workspace)) == workspace.resolve()


def test_a_scan_within_the_limit_holds_every_file(workspace: Path) -> None:
    assert len(scan_workspace(workspace, max_files=2)) == 2


def test_a_scan_beyond_the_limit_is_refused(workspace: Path) -> None:
    with pytest.raises(ValueError, match="exceeds file count limit"):
        scan_workspace(workspace, max_files=1)


def test_the_limit_counts_only_the_files_a_snapshot_holds(tmp_path: Path) -> None:
    (tmp_path / "kept.txt").write_text("x")
    (tmp_path / "node_modules").mkdir()
    for name in ("a.js", "b.js", "c.js"):
        (tmp_path / "node_modules" / name).write_text("x")
    (tmp_path / ".env").write_text("TOKEN=real\n")
    (tmp_path / "huge.bin").write_bytes(b"\0" * (MAX_FILE_SIZE + 1))

    assert set(scan_workspace(tmp_path, max_files=1)) == {"kept.txt"}


def test_a_scan_beyond_the_limit_stops_walking(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The first file past the limit ends the scan: a workspace too large to snapshot is not walked to its end."""
    for directory in ("a", "b", "c"):
        (tmp_path / directory).mkdir()
        (tmp_path / directory / "file.txt").write_text("x")
    walked: list[str] = []
    real_walk = os.walk

    def recording_walk(top: Path) -> Iterator[tuple[str, list[str], list[str]]]:
        for entry in real_walk(top):
            walked.append(entry[0])
            yield entry

    monkeypatch.setattr(os, "walk", recording_walk)

    with pytest.raises(ValueError, match="exceeds file count limit"):
        scan_workspace(tmp_path, max_files=1)

    assert len(walked) == 3, "the workspace root and the two directories that held the files up to the limit"


async def test_taking_a_snapshot_of_a_missing_workspace_is_refused_and_writes_nothing(
    store: LocalFileSnapshotStore, tmp_path: Path
) -> None:
    gone = tmp_path / "gone"

    with pytest.raises(ValueError, match="does not exist"):
        await store.take_snapshot(str(gone), SnapshotTrigger.MANUAL, "test")

    assert list(store._storage_path.iterdir()) == []


async def test_taking_a_snapshot_of_the_home_directory_is_refused_and_writes_nothing(
    store: LocalFileSnapshotStore, home: Path
) -> None:
    with pytest.raises(ValueError, match="root or home"):
        await store.take_snapshot("~", SnapshotTrigger.MANUAL, "test")

    assert list(store._storage_path.iterdir()) == []


async def test_taking_a_snapshot_of_a_workspace_with_too_many_files_is_refused_and_writes_nothing(
    store: LocalFileSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(local_store_module, "MAX_FILE_COUNT", 1)

    with pytest.raises(ValueError, match="exceeds file count limit"):
        await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")

    assert list(store._storage_path.iterdir()) == []


async def test_a_workspace_that_grew_past_the_limit_is_refused_even_when_it_has_snapshots(
    store: LocalFileSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "before the growth")
    monkeypatch.setattr(local_store_module, "MAX_FILE_COUNT", 2)
    (workspace / "docs" / "extra.txt").write_text("one file too many\n")

    with pytest.raises(ValueError, match="exceeds file count limit"):
        await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "after the growth")

    assert len(await store.list_snapshots(str(workspace))) == 1
