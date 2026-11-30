"""``get_snapshot_info``: what a store recorded with one snapshot.

The restore API reads the external effects a turn recorded with its snapshot to warn that a rollback cannot undo them.
A store that cannot answer silences that warning, so every store has to.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from myrm_agent_harness.agent.file_snapshot import FileSnapshotProtocol
from myrm_agent_harness.agent.file_snapshot.local_store import LocalFileSnapshotStore
from myrm_agent_harness.agent.file_snapshot.shadow_git_store import ShadowGitSnapshotStore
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


def test_every_store_implements_the_whole_protocol(tmp_path: Path) -> None:
    assert isinstance(LocalFileSnapshotStore(storage_path=tmp_path / "local"), FileSnapshotProtocol)
    assert isinstance(ShadowGitSnapshotStore(store_path=tmp_path / "shadow"), FileSnapshotProtocol)


async def test_the_info_of_a_snapshot_is_what_was_recorded_with_it(
    store: LocalFileSnapshotStore, workspace: Path
) -> None:
    snapshot_id = await store.take_snapshot(
        str(workspace),
        SnapshotTrigger.EXECUTE_TERMINAL,
        "ran a command",
        metadata={"external_effects": ["database"]},
    )

    info = await store.get_snapshot_info(snapshot_id)

    assert info is not None
    assert info.snapshot_id == snapshot_id
    assert info.working_dir == str(workspace.resolve())
    assert info.trigger is SnapshotTrigger.EXECUTE_TERMINAL
    assert info.description == "ran a command"
    assert info.file_count == 2
    assert info.metadata == {"external_effects": ["database"]}


async def test_the_info_of_a_snapshot_is_its_entry_in_the_list(store: LocalFileSnapshotStore, workspace: Path) -> None:
    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")

    assert [await store.get_snapshot_info(snapshot_id)] == await store.list_snapshots(str(workspace))


async def test_the_info_of_an_unknown_snapshot_is_none(store: LocalFileSnapshotStore) -> None:
    assert await store.get_snapshot_info("fs_unknown_0") is None


@pytest.mark.parametrize("manifest", [None, "{invalid json", "{}"], ids=["missing", "not json", "no fields"])
async def test_the_info_of_a_snapshot_without_a_readable_manifest_is_none(
    store: LocalFileSnapshotStore, workspace: Path, manifest: str | None
) -> None:
    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "baseline")
    snap_dir = store._find_snapshot_dir(snapshot_id)
    assert snap_dir is not None
    if manifest is None:
        (snap_dir / "manifest.json").unlink()
    else:
        (snap_dir / "manifest.json").write_text(manifest)

    assert await store.get_snapshot_info(snapshot_id) is None
