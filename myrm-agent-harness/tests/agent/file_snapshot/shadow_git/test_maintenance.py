"""Tests for the ShadowGitMaintenance mixin: ignore rules, index cleanup, project lookup and pruning.

Covers: DEFAULT_EXCLUDES against the shared directory list, drop_unstorable_from_index, find_project_for_commit,
        maybe_prune, orphan detection and the global size cap.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from myrm_agent_harness.agent.file_snapshot import shadow_git_maintenance as maint
from myrm_agent_harness.agent.file_snapshot.shadow_git_maintenance import DEFAULT_EXCLUDES
from myrm_agent_harness.agent.file_snapshot.shadow_git_store import ShadowGitSnapshotStore
from myrm_agent_harness.agent.file_snapshot.types import SnapshotTrigger
from myrm_agent_harness.agent.file_snapshot.workspace_admission import EXCLUDED_DIRS, MAX_FILE_SIZE


def test_the_ignore_rules_name_exactly_the_directories_both_stores_skip() -> None:
    ignored_dirs = {line.removesuffix("/") for line in DEFAULT_EXCLUDES.splitlines() if line.endswith("/")}

    assert ignored_dirs == EXCLUDED_DIRS


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "file.txt").write_text("content\n")
    return ws


# ------------------------------------------------------------------
# find_project_for_commit
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_find_project_for_commit_found(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    proj_hash, workdir = await store.find_project_for_commit(sid)
    assert proj_hash is not None
    assert workdir == str(workspace.resolve())


@pytest.mark.asyncio
async def test_find_project_for_commit_not_found(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    proj_hash, workdir = await store.find_project_for_commit("a" * 40)
    assert proj_hash is None
    assert workdir is None


# ------------------------------------------------------------------
# maybe_prune — idempotent, interval-gated
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_maybe_prune_creates_marker(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    marker = store._store_path / ".last_prune"
    assert marker.exists()


@pytest.mark.asyncio
async def test_maybe_prune_skips_within_interval(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    marker = store._store_path / ".last_prune"
    mtime_before = marker.stat().st_mtime

    await store.maybe_prune()
    mtime_after = marker.stat().st_mtime
    assert mtime_after == mtime_before


# ------------------------------------------------------------------
# orphan project detection
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_prune_orphan_removes_deleted_workspace(store: ShadowGitSnapshotStore, tmp_path: Path) -> None:
    ws = tmp_path / "ephemeral"
    ws.mkdir()
    (ws / "f.txt").write_text("data\n")
    await store.take_snapshot(str(ws), SnapshotTrigger.MANUAL, "ephemeral")

    projects_dir = store._git_dir / "projects"
    assert any(projects_dir.iterdir())

    shutil.rmtree(ws)

    await store._prune_orphan_projects()

    remaining = [f for f in projects_dir.iterdir() if f.suffix == ".json"]
    assert len(remaining) == 0


# ------------------------------------------------------------------
# project metadata
# ------------------------------------------------------------------


# ------------------------------------------------------------------
# drop_unstorable_from_index
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_drop_unstorable_from_index(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    """Files > 10MB should be dropped from the git index."""
    large = workspace / "oversized.bin"
    large.write_bytes(b"\x00" * (MAX_FILE_SIZE + 1))

    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "with oversized")
    snaps = await store.list_snapshots(str(workspace))
    assert snaps[0].file_count == 1  # only file.txt, not oversized.bin


# ------------------------------------------------------------------
# _bare_env isolation
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_bare_env_strips_work_tree(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    """_bare_env() should not contain GIT_WORK_TREE or GIT_INDEX_FILE."""
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    env = store._bare_env()
    assert "GIT_WORK_TREE" not in env
    assert "GIT_INDEX_FILE" not in env
    assert env["GIT_DIR"] == str(store._git_dir)


# ------------------------------------------------------------------
# project metadata
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_project_metadata_created(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    projects_dir = store._git_dir / "projects"
    meta_files = list(projects_dir.glob("*.json"))
    assert len(meta_files) == 1
    meta = json.loads(meta_files[0].read_text())
    assert "workdir" in meta
    assert "created_at" in meta
    assert "last_touch" in meta


# ------------------------------------------------------------------
# edge coverage: oversized workspace, index drop failures
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_drop_oversized_ls_failure(
    store: ShadowGitSnapshotStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail_ls(*args: str, **kwargs: object) -> str:
        raise RuntimeError("git ls-files failed")

    monkeypatch.setattr(store, "_run_cmd", fail_ls)
    await store.drop_unstorable_from_index({}, tmp_path)  # should not raise


@pytest.mark.asyncio
async def test_drop_oversized_skips_blank_and_stat_failure(
    store: ShadowGitSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_run_cmd(*args: str, **kwargs: object) -> str:
        if args[0] == "git" and args[1] == "ls-files":
            return "file.txt\n\n"
        return ""

    def fail_stat(self: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        raise OSError("stat failed")

    monkeypatch.setattr(store, "_run_cmd", fake_run_cmd)
    monkeypatch.setattr(Path, "stat", fail_stat)
    await store.drop_unstorable_from_index({}, workspace)  # blank line + stat error tolerated


@pytest.mark.asyncio
async def test_drop_oversized_removes_large_cached_file(
    store: ShadowGitSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    big = workspace / "big.bin"
    big.write_bytes(b"\x00" * (MAX_FILE_SIZE + 1))
    removed: list[str] = []

    async def fake_run_cmd(*args: str, **kwargs: object) -> str:
        if args[0] == "git" and args[1] == "ls-files":
            return "big.bin\n"
        if args[0] == "git" and args[1] == "rm":
            removed.append(args[-1])
        return ""

    monkeypatch.setattr(store, "_run_cmd", fake_run_cmd)
    await store.drop_unstorable_from_index({}, workspace)
    assert removed == ["big.bin"]


# ------------------------------------------------------------------
# edge coverage: find_project_for_commit / prune / size cap
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_find_project_projects_dir_missing(store: ShadowGitSnapshotStore) -> None:
    assert await store.find_project_for_commit("a" * 40) == (None, None)


@pytest.mark.asyncio
async def test_find_project_skips_non_json(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    (store._git_dir / "projects" / "stray.txt").write_text("x")
    assert await store.find_project_for_commit("a" * 40) == (None, None)


@pytest.mark.asyncio
async def test_find_project_bad_metadata(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    sid = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    meta = next((store._git_dir / "projects").glob("*.json"))
    meta.write_text("{broken")
    assert await store.find_project_for_commit(sid) == (None, None)


@pytest.mark.asyncio
async def test_find_project_command_failures(
    store: ShadowGitSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")

    async def fail_commands(*args: str, **kwargs: object) -> str:
        raise RuntimeError("git command failed")

    monkeypatch.setattr(store, "_run_cmd", fail_commands)
    assert await store.find_project_for_commit("a" * 40) == (None, None)


@pytest.mark.asyncio
async def test_maybe_prune_bad_marker(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    marker = store._store_path / ".last_prune"
    marker.write_text("not-a-number")
    await store.maybe_prune()  # should not raise
    assert marker.read_text().strip() != "not-a-number"


@pytest.mark.asyncio
async def test_prune_orphan_projects_dir_missing(store: ShadowGitSnapshotStore) -> None:
    await store._prune_orphan_projects()  # no-op


@pytest.mark.asyncio
async def test_prune_orphan_skips_non_json_and_bad_meta(store: ShadowGitSnapshotStore, tmp_path: Path) -> None:
    ws = tmp_path / "ephemeral"
    ws.mkdir()
    (ws / "f.txt").write_text("data\n")
    await store.take_snapshot(str(ws), SnapshotTrigger.MANUAL, "ephemeral")
    projects_dir = store._git_dir / "projects"
    (projects_dir / "stray.txt").write_text("x")
    meta = next(projects_dir.glob("*.json"))
    meta.write_text("{broken")
    await store._prune_orphan_projects()  # should not raise
    assert meta.exists()


@pytest.mark.asyncio
async def test_prune_orphan_update_ref_failure(
    store: ShadowGitSnapshotStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ephemeral"
    ws.mkdir()
    (ws / "f.txt").write_text("data\n")
    await store.take_snapshot(str(ws), SnapshotTrigger.MANUAL, "ephemeral")

    async def fail_update_ref(*args: str, **kwargs: object) -> str:
        if "update-ref" in args:
            raise RuntimeError("update-ref failed")
        return ""

    monkeypatch.setattr(store, "_run_cmd", fail_update_ref)
    shutil.rmtree(ws)
    await store._prune_orphan_projects()  # should not raise


@pytest.mark.asyncio
async def test_enforce_global_size_cap_runs_gc(
    store: ShadowGitSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    monkeypatch.setattr(maint, "_MAX_TOTAL_SIZE_MB", 0)
    called = False

    async def fake_gc(*args: str, **kwargs: object) -> str:
        nonlocal called
        called = True
        return ""

    monkeypatch.setattr(store, "_git_in_store", fake_gc)
    await store._enforce_global_size_cap()
    assert called is True


@pytest.mark.asyncio
async def test_enforce_global_size_cap_gc_failure(
    store: ShadowGitSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")
    monkeypatch.setattr(maint, "_MAX_TOTAL_SIZE_MB", 0)

    async def fail_gc(*args: str, **kwargs: object) -> str:
        raise RuntimeError("gc failed")

    monkeypatch.setattr(store, "_git_in_store", fail_gc)
    await store._enforce_global_size_cap()  # should not raise
