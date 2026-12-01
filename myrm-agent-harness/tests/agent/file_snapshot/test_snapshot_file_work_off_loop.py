"""The file work of both snapshot stores runs in worker threads, never on the event loop's thread.

A snapshot is taken at the start of every turn, and the server's event loop streams every chat at once. Walking or
copying a workspace of thousands of files on that loop stalls all of them for as long as the files take to read;
measured on a 10,000-file workspace that was 0.2 s for the git store's two scans and 3 s for the file-copy store.
Each test records the thread that runs the file work and asserts it is not the one the test's loop runs on.
"""

from __future__ import annotations

import os
import shutil
import threading
from collections.abc import Callable
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from myrm_agent_harness.agent.file_snapshot import local_store as local_store_module
from myrm_agent_harness.agent.file_snapshot import shadow_git_maintenance
from myrm_agent_harness.agent.file_snapshot.local_store import LocalFileSnapshotStore
from myrm_agent_harness.agent.file_snapshot.local_store_files import changes_since, copy_back, copy_in, scan_workspace
from myrm_agent_harness.agent.file_snapshot.shadow_git_store import ShadowGitSnapshotStore
from myrm_agent_harness.agent.file_snapshot.types import SnapshotTrigger
from myrm_agent_harness.core.security.path import is_sensitive_file


def _recording[**P, R](threads: set[int], real: Callable[P, R]) -> Callable[P, R]:
    """``real``, noting the thread each call runs on."""

    def call(*args: P.args, **kwargs: P.kwargs) -> R:
        threads.add(threading.get_ident())
        return real(*args, **kwargs)

    return call


def _assert_off_the_loop_thread(threads: set[int]) -> None:
    assert threads, "the file work never ran"
    assert threading.get_ident() not in threads, "the file work ran on the event loop's thread"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "main.py").write_text("print('main')\n")
    return ws


@pytest.mark.skipif(shutil.which("git") is None, reason="git not found")
class TestShadowGitScans:
    @pytest.fixture
    def store(self, tmp_path: Path) -> ShadowGitSnapshotStore:
        return ShadowGitSnapshotStore(store_path=tmp_path / "snapshots")

    async def test_the_workspace_walk_runs_in_a_worker_thread(
        self, store: ShadowGitSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        threads: set[int] = set()
        monkeypatch.setattr(os, "walk", _recording(threads, os.walk))

        assert await store.is_oversized_workspace(str(workspace)) is False

        _assert_off_the_loop_thread(threads)

    async def test_the_index_check_runs_in_a_worker_thread(
        self, store: ShadowGitSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        threads: set[int] = set()
        monkeypatch.setattr(shadow_git_maintenance, "is_sensitive_file", _recording(threads, is_sensitive_file))
        run_cmd = AsyncMock(return_value="main.py\n.env\n")
        monkeypatch.setattr(store, "_run_cmd", run_cmd)

        await store.drop_unstorable_from_index({}, workspace)

        _assert_off_the_loop_thread(threads)
        removed = [call.args[-1] for call in run_cmd.await_args_list if call.args[:2] == ("git", "rm")]
        assert removed == [".env"], "the credential staged in the index was not removed"


class TestLocalStoreFileWork:
    @pytest.fixture
    def store(self, tmp_path: Path) -> LocalFileSnapshotStore:
        return LocalFileSnapshotStore(storage_path=tmp_path / "local_snapshots")

    async def test_taking_a_snapshot_scans_and_copies_in_a_worker_thread(
        self, store: LocalFileSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        scanned: set[int] = set()
        copied: set[int] = set()
        monkeypatch.setattr(local_store_module, "scan_workspace", _recording(scanned, scan_workspace))
        monkeypatch.setattr(local_store_module, "copy_in", _recording(copied, copy_in))

        await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL)

        _assert_off_the_loop_thread(scanned)
        _assert_off_the_loop_thread(copied)

    async def test_restoring_a_snapshot_reads_its_plan_and_copies_back_in_worker_threads(
        self, store: LocalFileSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL)
        (workspace / "main.py").write_text("edited\n")
        planned: set[int] = set()
        copied: set[int] = set()
        monkeypatch.setattr(store, "_find_snapshot_dir", _recording(planned, store._find_snapshot_dir))
        monkeypatch.setattr(local_store_module, "copy_back", _recording(copied, copy_back))

        result = await store.restore(snapshot_id)

        assert result.success is True
        assert (workspace / "main.py").read_text() == "print('main')\n"
        _assert_off_the_loop_thread(planned)
        _assert_off_the_loop_thread(copied)

    async def test_diffing_a_snapshot_walks_in_a_worker_thread(
        self, store: LocalFileSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL)
        threads: set[int] = set()
        monkeypatch.setattr(local_store_module, "changes_since", _recording(threads, changes_since))

        await store.diff(snapshot_id)

        _assert_off_the_loop_thread(threads)

    async def test_listing_snapshots_reads_manifests_in_a_worker_thread(
        self, store: LocalFileSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL)
        threads: set[int] = set()
        monkeypatch.setattr(store, "_workspace_dir", _recording(threads, store._workspace_dir))

        assert len(await store.list_snapshots(str(workspace))) == 1

        _assert_off_the_loop_thread(threads)

    async def test_deleting_a_snapshot_removes_its_tree_in_a_worker_thread(
        self, store: LocalFileSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL)
        threads: set[int] = set()
        monkeypatch.setattr(store, "_find_snapshot_dir", _recording(threads, store._find_snapshot_dir))

        assert await store.delete_snapshot(snapshot_id) is True

        _assert_off_the_loop_thread(threads)

    async def test_cleanup_prunes_in_a_worker_thread(
        self, store: LocalFileSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for step in range(3):
            (workspace / "main.py").write_text(f"{step}\n")
            await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL)
        threads: set[int] = set()
        monkeypatch.setattr(store, "_find_snapshot_dir", _recording(threads, store._find_snapshot_dir))

        assert await store.cleanup(str(workspace), max_snapshots=1) == 2

        _assert_off_the_loop_thread(threads)
