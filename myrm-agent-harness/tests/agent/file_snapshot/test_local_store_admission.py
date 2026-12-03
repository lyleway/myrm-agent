"""What the file-copy store's scan admits: the directories it skips, the files it holds, the file limit.

The workspaces both stores refuse, and the directories they skip, are held against both in
``test_workspace_admission.py``. This file covers the part that is the file-copy store's own: its scan counts the files
a snapshot holds, so a credential or a file above the size limit costs nothing against the limit.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from myrm_agent_harness.agent.file_snapshot import workspace_admission
from myrm_agent_harness.agent.file_snapshot.local_store import LocalFileSnapshotStore
from myrm_agent_harness.agent.file_snapshot.local_store_files import scan_workspace
from myrm_agent_harness.agent.file_snapshot.types import SnapshotTrigger
from myrm_agent_harness.agent.file_snapshot.workspace_admission import (
    EXCLUDED_DIRS,
    MAX_FILE_SIZE,
    RefusalReason,
    WorkspaceRefusedError,
)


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


def test_a_scan_within_the_limit_holds_every_file(workspace: Path) -> None:
    assert len(scan_workspace(workspace, max_files=2)) == 2


def test_a_scan_beyond_the_limit_is_refused(workspace: Path) -> None:
    with pytest.raises(WorkspaceRefusedError, match="exceeds file count limit") as refused:
        scan_workspace(workspace, max_files=1)

    assert refused.value.reason is RefusalReason.TOO_MANY_FILES


def test_the_limit_counts_only_the_files_a_snapshot_holds(tmp_path: Path) -> None:
    (tmp_path / "kept.txt").write_text("x")
    (tmp_path / "node_modules").mkdir()
    for name in ("a.js", "b.js", "c.js"):
        (tmp_path / "node_modules" / name).write_text("x")
    (tmp_path / ".env").write_text("TOKEN=real\n")
    (tmp_path / "huge.bin").write_bytes(b"\0" * (MAX_FILE_SIZE + 1))

    assert set(scan_workspace(tmp_path, max_files=1)) == {"kept.txt"}


def test_no_excluded_directory_is_scanned(workspace: Path) -> None:
    """Every name of the shared exclusion list stays out, at the root of the workspace and below it."""
    for name in EXCLUDED_DIRS:
        for parent in (workspace, workspace / "docs"):
            (parent / name).mkdir()
            (parent / name / "kept_out.txt").write_text("generated\n")

    assert set(scan_workspace(workspace)) == {"main.py", "docs/readme.txt"}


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

    with pytest.raises(WorkspaceRefusedError, match="exceeds file count limit"):
        scan_workspace(tmp_path, max_files=1)

    assert len(walked) == 3, "the workspace root and the two directories that held the files up to the limit"


async def test_a_workspace_that_grew_past_the_limit_is_refused_even_when_it_has_snapshots(
    store: LocalFileSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "before the growth")
    monkeypatch.setattr(workspace_admission, "MAX_FILE_COUNT", 2)
    (workspace / "docs" / "extra.txt").write_text("one file too many\n")

    with pytest.raises(WorkspaceRefusedError, match="exceeds file count limit"):
        await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "after the growth")

    assert len(await store.list_snapshots(str(workspace))) == 1
