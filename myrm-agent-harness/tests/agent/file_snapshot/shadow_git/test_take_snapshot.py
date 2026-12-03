"""Taking a snapshot with the shadow git store: what a snapshot holds and what it leaves out.

Covers: the commit a snapshot is, the credentials, oversized files and directories a snapshot leaves out, the skip
for a workspace that did not change, projects sharing one store, and the project metadata every snapshot refreshes.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from myrm_agent_harness.agent.file_snapshot.shadow_git_format import is_commit_id, project_hash
from myrm_agent_harness.agent.file_snapshot.shadow_git_store import ShadowGitSnapshotStore
from myrm_agent_harness.agent.file_snapshot.types import SnapshotTrigger
from myrm_agent_harness.agent.file_snapshot.workspace_admission import EXCLUDED_DIRS, MAX_FILE_SIZE


async def _tree(store: ShadowGitSnapshotStore, snapshot_id: str) -> set[str]:
    """The paths a snapshot holds."""
    listed = await store._run_cmd("git", "ls-tree", "-r", "--name-only", snapshot_id, env=store._bare_env())
    return set(listed.split())


async def test_a_snapshot_is_a_commit_id(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")

    assert is_commit_id(snapshot_id)


async def test_a_snapshot_holds_the_ordinary_files(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")

    assert await _tree(store, snapshot_id) == {"hello.py", "sub/data.txt"}


@pytest.mark.parametrize(
    "name",
    [".env", ".env.production", "secrets.json", "app.db", "id_rsa", "key.pem", "cfg/id_ed25519"],
)
async def test_a_credential_leaves_the_index_before_the_commit(
    store: ShadowGitSnapshotStore, workspace: Path, name: str
) -> None:
    """``git add --all`` stages the whole tree, so a credential has to be taken out of the index again."""
    target = workspace / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("DB_URL=postgres://real:pw@host/db\n")

    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")

    assert name not in await _tree(store, snapshot_id)


async def test_a_file_above_the_size_limit_is_left_out(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    (workspace / "bigfile.bin").write_bytes(b"\x00" * (MAX_FILE_SIZE + 1))

    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "with large")

    assert await _tree(store, snapshot_id) == {"hello.py", "sub/data.txt"}
    assert (await store.list_snapshots(str(workspace)))[0].file_count == 2


async def test_no_excluded_directory_is_snapshotted(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    """Every name of the shared exclusion list stays out, at the root of the workspace and below it."""
    for name in EXCLUDED_DIRS:
        for parent in (workspace, workspace / "sub"):
            (parent / name).mkdir()
            (parent / name / "kept_out.txt").write_text("generated\n")

    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "with every excluded directory")

    assert await _tree(store, snapshot_id) == {"hello.py", "sub/data.txt"}


async def test_the_users_own_git_is_never_touched(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "test")

    assert not (workspace / ".git").exists()
    assert not (workspace / ".gitignore").exists()


async def test_an_unchanged_workspace_gets_the_same_snapshot_again(
    store: ShadowGitSnapshotStore, workspace: Path
) -> None:
    first = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "first")
    second = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "second")

    assert first == second
    assert len(await store.list_snapshots(str(workspace))) == 1


async def test_a_changed_workspace_gets_a_new_snapshot(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    first = await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "first")
    (workspace / "hello.py").write_text("print('changed')\n")

    second = await store.take_snapshot(str(workspace), SnapshotTrigger.WRITE_FILE, "second")

    assert first != second


async def test_projects_share_one_store_and_keep_their_own_chain(store: ShadowGitSnapshotStore, tmp_path: Path) -> None:
    workspaces = []
    for name in ("project_a", "project_b"):
        ws = tmp_path / name
        ws.mkdir()
        (ws / f"{name}.txt").write_text(f"{name}\n")
        workspaces.append(ws)

    ids = [await store.take_snapshot(str(ws), SnapshotTrigger.MANUAL, ws.name) for ws in workspaces]

    assert ids[0] != ids[1]
    for ws, snapshot_id in zip(workspaces, ids, strict=True):
        assert [s.snapshot_id for s in await store.list_snapshots(str(ws))] == [snapshot_id]


async def test_every_snapshot_refreshes_the_project_metadata(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "first")
    meta_path = store._project_meta_path(project_hash(str(workspace.resolve())))
    first = json.loads(meta_path.read_text())

    time.sleep(0.01)
    (workspace / "hello.py").write_text("v2\n")
    await store.take_snapshot(str(workspace), SnapshotTrigger.WRITE_FILE, "second")

    second = json.loads(meta_path.read_text())
    assert second["last_touch"] >= first["last_touch"]
    assert second["created_at"] == first["created_at"]


async def test_corrupt_project_metadata_is_rebuilt_by_the_next_snapshot(
    store: ShadowGitSnapshotStore, workspace: Path
) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "first")
    meta_path = store._project_meta_path(project_hash(str(workspace.resolve())))
    meta_path.write_text("{corrupt")

    (workspace / "hello.py").write_text("v2\n")
    await store.take_snapshot(str(workspace), SnapshotTrigger.WRITE_FILE, "second")

    assert json.loads(meta_path.read_text())["workdir"] == str(workspace.resolve())
