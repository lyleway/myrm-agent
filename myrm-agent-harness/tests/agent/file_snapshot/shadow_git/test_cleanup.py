"""Trimming a project's shadow git snapshots: the list shrinks and the disk space can be freed.

Git keeps every object a ref still reaches, so a cleanup that only hides the old snapshots from the list frees nothing.
These tests run ``git gc`` after a cleanup and compare what the store occupies with a store that was never cleaned.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from myrm_agent_harness.agent.file_snapshot import shadow_git_history
from myrm_agent_harness.agent.file_snapshot.shadow_git_store import ShadowGitSnapshotStore
from myrm_agent_harness.agent.file_snapshot.types import SnapshotTrigger
from myrm_agent_harness.infra.atomic_write import async_atomic_write

_ALL = 100


async def _chain(store: ShadowGitSnapshotStore, workspace: Path, length: int) -> list[str]:
    """``length`` snapshots of ``workspace``, oldest first, each taken after a change."""
    ids = []
    for step in range(length):
        (workspace / "hello.py").write_text(f"v{step}\n")
        ids.append(await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, f"step-{step}"))
    return ids


async def _listed(store: ShadowGitSnapshotStore, workspace: Path) -> list[str]:
    return [s.snapshot_id for s in await store.list_snapshots(str(workspace), limit=_ALL)]


def _shallow_roots(store: ShadowGitSnapshotStore) -> list[str]:
    return (store._git_dir / "shallow").read_text().split()


def _object_bytes(store: ShadowGitSnapshotStore) -> int:
    return sum(f.stat().st_size for f in (store._git_dir / "objects").rglob("*") if f.is_file())


async def test_a_cleanup_keeps_the_newest_snapshots(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    ids = await _chain(store, workspace, 6)

    deleted = await store.cleanup(str(workspace), max_snapshots=3)

    assert deleted == 3
    assert await _listed(store, workspace) == ids[:2:-1]


async def test_a_cleaned_up_snapshot_no_longer_resolves_to_a_project(
    store: ShadowGitSnapshotStore, workspace: Path
) -> None:
    ids = await _chain(store, workspace, 6)

    await store.cleanup(str(workspace), max_snapshots=3)

    for removed in ids[:3]:
        assert await store.find_project_for_commit(removed) == (None, None)
    for kept in ids[3:]:
        assert (await store.find_project_for_commit(kept))[1] == str(workspace.resolve())


async def test_a_cleanup_within_the_limit_changes_nothing(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    ids = await _chain(store, workspace, 3)

    assert await store.cleanup(str(workspace), max_snapshots=5) == 0

    assert await _listed(store, workspace) == ids[::-1]
    assert not (store._git_dir / "shallow").exists()


async def test_the_oldest_kept_snapshot_becomes_the_root_of_the_chain(
    store: ShadowGitSnapshotStore, workspace: Path
) -> None:
    ids = await _chain(store, workspace, 6)

    await store.cleanup(str(workspace), max_snapshots=3)

    assert _shallow_roots(store) == [ids[3]]


async def test_a_second_cleanup_with_nothing_more_to_cut_changes_nothing(
    store: ShadowGitSnapshotStore, workspace: Path
) -> None:
    await _chain(store, workspace, 6)
    await store.cleanup(str(workspace), max_snapshots=3)
    roots = _shallow_roots(store)

    assert await store.cleanup(str(workspace), max_snapshots=3) == 0

    assert _shallow_roots(store) == roots


async def test_the_chain_goes_on_growing_after_a_cleanup(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    ids = await _chain(store, workspace, 6)
    await store.cleanup(str(workspace), max_snapshots=3)
    (workspace / "hello.py").write_text("after the cleanup\n")
    newest = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "after")

    assert await _listed(store, workspace) == [newest, *ids[:2:-1]]
    assert await store.cleanup(str(workspace), max_snapshots=2) == 2
    assert await _listed(store, workspace) == [newest, ids[5]]
    assert len(_shallow_roots(store)) == 2


async def test_two_projects_are_cleaned_up_independently(store: ShadowGitSnapshotStore, tmp_path: Path) -> None:
    workspaces = []
    for name in ("project_a", "project_b"):
        ws = tmp_path / name
        ws.mkdir()
        workspaces.append(ws)
    ids_a = await _chain(store, workspaces[0], 6)
    ids_b = await _chain(store, workspaces[1], 6)

    assert await store.cleanup(str(workspaces[0]), max_snapshots=3) == 3
    assert await _listed(store, workspaces[1]) == ids_b[::-1]

    assert await store.cleanup(str(workspaces[1]), max_snapshots=2) == 4
    assert await _listed(store, workspaces[0]) == ids_a[:2:-1]
    assert await _listed(store, workspaces[1]) == ids_b[:3:-1]
    assert sorted(_shallow_roots(store)) == sorted([ids_a[3], ids_b[4]])


async def test_cleanups_running_at_once_each_keep_their_cut(
    store: ShadowGitSnapshotStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ``shallow`` file is the whole store's: a cleanup that read it before another wrote must not undo that cut."""
    workspaces = []
    for name in ("project_a", "project_b"):
        ws = tmp_path / name
        ws.mkdir()
        workspaces.append(ws)
    ids_a = await _chain(store, workspaces[0], 6)
    ids_b = await _chain(store, workspaces[1], 6)

    async def slow_write(path: Path, content: str) -> None:
        await asyncio.sleep(0.05)  # holds the file's old content in view of the cleanup that starts meanwhile
        await async_atomic_write(path, content)

    monkeypatch.setattr(shadow_git_history, "async_atomic_write", slow_write)

    deleted = await asyncio.gather(
        store.cleanup(str(workspaces[0]), max_snapshots=3), store.cleanup(str(workspaces[1]), max_snapshots=3)
    )

    assert list(deleted) == [3, 3]
    assert sorted(_shallow_roots(store)) == sorted([ids_a[3], ids_b[3]])
    assert await _listed(store, workspaces[0]) == ids_a[:2:-1]
    assert await _listed(store, workspaces[1]) == ids_b[:2:-1]


async def test_a_cleanup_that_cannot_write_its_shallow_file_deletes_nothing(
    store: ShadowGitSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = await _chain(store, workspace, 6)

    async def fail_write(path: Path, content: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(shadow_git_history, "async_atomic_write", fail_write)

    assert await store.cleanup(str(workspace), max_snapshots=3) == 0

    assert await _listed(store, workspace) == ids[::-1]


async def test_a_cleanup_frees_disk_space_at_the_next_git_gc(tmp_path: Path, workspace: Path) -> None:
    """The same six snapshots in two stores; only one is cleaned up, then both run ``git gc``."""
    cleaned = ShadowGitSnapshotStore(store_path=tmp_path / "cleaned")
    kept = ShadowGitSnapshotStore(store_path=tmp_path / "kept")
    for step in range(6):
        (workspace / "blob.bin").write_bytes(os.urandom(200_000))  # incompressible and different every time
        for store in (cleaned, kept):
            await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, f"step-{step}")

    assert await cleaned.cleanup(str(workspace), max_snapshots=2) == 4
    for store in (cleaned, kept):
        await store._git_in_store("gc", "--prune=now")

    assert _object_bytes(cleaned) < _object_bytes(kept) * 0.6


async def test_the_kept_snapshots_still_restore_after_the_space_was_freed(
    store: ShadowGitSnapshotStore, workspace: Path
) -> None:
    ids = await _chain(store, workspace, 6)
    await store.cleanup(str(workspace), max_snapshots=2)
    await store._git_in_store("gc", "--prune=now")
    (workspace / "hello.py").write_text("changed after the cleanup\n")

    for snapshot_id, expected in ((ids[4], "v4\n"), (ids[5], "v5\n")):
        result = await store.restore(snapshot_id)

        assert result.success is True
        assert (workspace / "hello.py").read_text() == expected
