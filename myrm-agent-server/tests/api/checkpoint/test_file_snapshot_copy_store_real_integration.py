"""Real end-to-end integration test: checkpoint API + real file-copy store.

Non-mocked: with no git on PATH the harness factory falls back to LocalFileSnapshotStore by itself, and the HTTP
checkpoint API drives that store on real files, links and permission bits.

Covers: create, list, diff, restore (with a pre-rollback snapshot) and delete; a restore bringing back permission bits
and mtime; a restore that never writes outside the workspace, whether a link stands where a directory was recorded or
a recorded file became a hard link to a file outside; and the snapshot SnapshotInterceptor takes for a turn being
listed and restorable.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import AsyncIterator, Iterator
from importlib import import_module
from pathlib import Path
from stat import S_IMODE
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from httpx import ASGITransport
from myrm_agent_harness.agent.file_snapshot.local_store import LocalFileSnapshotStore
from myrm_agent_harness.agent.file_snapshot.restore_inbox import drain_restore_notifications

from tests.support.minimal_app import build_minimal_app

checkpoint_router_module = import_module("app.api.checkpoint.router")
factory_module = import_module("myrm_agent_harness.agent.file_snapshot.factory")

_API = "/api/v1/checkpoint/file-snapshot"
# Whole seconds in the past: any filesystem keeps them exactly, and a later write is always newer.
_RECORDED_MTIME_NS = 1_700_000_000 * 1_000_000_000
_POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="links and permission bits need POSIX")


@pytest.fixture(autouse=True)
def _copy_store_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Hide git from the factory's probe so it picks the copy store itself, and empty every store cache."""
    without_git = tmp_path / "bin"
    without_git.mkdir()
    monkeypatch.setenv("PATH", str(without_git))
    monkeypatch.setenv("MYRM_DATA_DIR", str(tmp_path / "myrm-data"))
    monkeypatch.setattr(factory_module, "_cached_store", None)
    monkeypatch.setattr(checkpoint_router_module, "_file_snapshot_store", None)
    drain_restore_notifications()
    yield
    drain_restore_notifications()  # a restore notifies the agent: the notice must not reach another test


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    (ws / "docs").mkdir(parents=True)
    (ws / "app.py").write_text("def main(): pass\n")
    (ws / "docs" / "readme.txt").write_text("recorded readme\n")
    for path in ws.rglob("*"):
        if path.is_file():
            os.utime(path, ns=(_RECORDED_MTIME_NS, _RECORDED_MTIME_NS))
    return ws


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    """A directory beside the workspace with a file that no restore may touch."""
    directory = tmp_path / "outside"
    directory.mkdir()
    (directory / "secret.txt").write_text("outside content\n")
    return directory


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=ASGITransport(app=build_minimal_app("checkpoint")),
        base_url="http://testserver",
        headers={"Content-Type": "application/json"},
        timeout=60.0,
    ) as http_client:
        yield http_client


async def _create(client: httpx.AsyncClient, working_dir: Path) -> str:
    response = await client.post(f"{_API}/create", json={"working_dir": str(working_dir), "description": "baseline"})
    assert response.status_code == 200
    return str(response.json()["snapshot_id"])


async def _list(client: httpx.AsyncClient, working_dir: Path) -> list[dict[str, object]]:
    response = await client.get(f"{_API}/list", params={"working_dir": str(working_dir)})
    assert response.status_code == 200
    return list(response.json()["snapshots"])


async def _restore(client: httpx.AsyncClient, snapshot_id: str) -> dict[str, object]:
    response = await client.post(f"{_API}/restore", json={"snapshot_id": snapshot_id})
    assert response.status_code == 200
    return dict(response.json())


@pytest.mark.asyncio
async def test_http_full_lifecycle_with_the_real_file_copy_store(
    client: httpx.AsyncClient, workspace: Path, tmp_path: Path
) -> None:
    """create, list, diff, restore (with a pre-rollback snapshot) and delete, on the store the factory picked."""
    sid = await _create(client, workspace)
    assert isinstance(factory_module.get_cached_store(), LocalFileSnapshotStore)  # git is hidden: the factory chose it
    assert (tmp_path / "myrm-data" / "file_snapshots" / "local").is_dir()  # and kept its copies in the test's state root
    assert [(s["snapshot_id"], s["description"], s["file_count"]) for s in await _list(client, workspace)] == [
        (sid, "baseline", 2)
    ]

    (workspace / "app.py").write_text("def main(): print('v2')\n")
    diff = (await client.get(f"{_API}/{sid}/diff")).json()
    assert [(c["path"], c["change_type"]) for c in diff["changes"]] == [("app.py", "modified")]

    body = await _restore(client, sid)
    assert (body["success"], body["files_restored"]) == (True, 2)
    assert body["pre_rollback_snapshot_id"] not in (None, sid)
    assert (workspace / "app.py").read_text() == "def main(): pass\n"

    assert (await client.request("DELETE", f"{_API}/{sid}")).status_code == 200
    assert (await client.request("DELETE", f"{_API}/{sid}")).status_code == 404
    assert [s["snapshot_id"] for s in await _list(client, workspace)] == [body["pre_rollback_snapshot_id"]]


@_POSIX_ONLY
@pytest.mark.asyncio
async def test_a_restore_brings_back_permission_bits_and_mtime(client: httpx.AsyncClient, workspace: Path) -> None:
    script = workspace / "run.sh"
    script.write_text("#!/bin/sh\necho recorded\n")
    script.chmod(0o750)
    os.utime(script, ns=(_RECORDED_MTIME_NS, _RECORDED_MTIME_NS))
    sid = await _create(client, workspace)
    script.write_text("#!/bin/sh\necho changed\n")
    script.chmod(0o600)

    assert (await _restore(client, sid))["success"] is True

    restored = script.stat()
    assert script.read_text() == "#!/bin/sh\necho recorded\n"
    assert S_IMODE(restored.st_mode) == 0o750
    assert restored.st_mtime_ns == _RECORDED_MTIME_NS


@_POSIX_ONLY
@pytest.mark.asyncio
async def test_a_restore_replaces_a_link_standing_where_a_directory_was_recorded(
    client: httpx.AsyncClient, workspace: Path, outside: Path
) -> None:
    """A link that took the place of docs/ is replaced by the directory; nothing lands where it pointed."""
    sid = await _create(client, workspace)
    shutil.rmtree(workspace / "docs")
    (workspace / "docs").symlink_to(outside, target_is_directory=True)

    assert (await _restore(client, sid))["success"] is True

    assert sorted(entry.name for entry in outside.iterdir()) == ["secret.txt"]
    assert (outside / "secret.txt").read_text() == "outside content\n"
    docs = workspace / "docs"
    assert docs.is_dir()
    assert not docs.is_symlink()
    assert (docs / "readme.txt").read_text() == "recorded readme\n"


@_POSIX_ONLY
@pytest.mark.asyncio
async def test_a_restore_does_not_write_into_a_file_that_a_hard_link_shares_with_one_outside(
    client: httpx.AsyncClient, workspace: Path, outside: Path
) -> None:
    """A recorded file that became a hard link to a file outside is replaced by a new file, not written through."""
    sid = await _create(client, workspace)
    (workspace / "app.py").unlink()
    os.link(outside / "secret.txt", workspace / "app.py")

    assert (await _restore(client, sid))["success"] is True

    assert (outside / "secret.txt").read_text() == "outside content\n"
    assert (workspace / "app.py").read_text() == "def main(): pass\n"
    assert (outside / "secret.txt").stat().st_nlink == 1


@pytest.mark.asyncio
async def test_interceptor_snapshots_are_listed_and_restorable_with_the_file_copy_store(
    client: httpx.AsyncClient, workspace: Path
) -> None:
    """The snapshot SnapshotInterceptor takes for a turn lands in the store the API reads; a restore undoes the turn."""
    from app.services.checkpoint.snapshot_service import SnapshotInterceptor

    ws = str(workspace)
    with patch.object(SnapshotInterceptor, "_emit_snapshot_event", new_callable=AsyncMock):
        await SnapshotInterceptor()._safe_snapshot_with_lock(
            workspace_path=ws,
            action_type="bash",
            chat_id="copy-store-session",
            agent_id="unknown_agent",
            turn_id="turn-1",
            cache_key=(ws, "turn-1"),
            metadata={"agent_id": "unknown_agent"},
        )
    (workspace / "app.py").write_text("def main(): print('the turn changed this')\n")

    [snapshot] = await _list(client, workspace)
    assert snapshot["trigger"] == "execute_terminal"
    assert (await _restore(client, str(snapshot["snapshot_id"])))["success"] is True
    assert (workspace / "app.py").read_text() == "def main(): pass\n"
