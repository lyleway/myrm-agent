"""POST /api/v1/checkpoint/file-snapshot/create when the store refuses the workspace.

A store refuses a workspace that is missing, is the filesystem root or the home directory, or holds more files than a
snapshot may. That is the caller's input, not a fault of the store, so the endpoint answers 422 with the stable code
of the refusal and the UI can tell the user why; a fault of the store still answers 500.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from importlib import import_module
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from httpx import ASGITransport
from myrm_agent_harness.agent.file_snapshot import workspace_admission
from myrm_agent_harness.agent.file_snapshot.local_store import LocalFileSnapshotStore

from tests.support.minimal_app import build_minimal_app

checkpoint_router_module = import_module("app.api.checkpoint.router")

_CREATE = "/api/v1/checkpoint/file-snapshot/create"


@pytest.fixture(autouse=True)
def _reset_store() -> AsyncIterator[None]:
    saved = checkpoint_router_module._file_snapshot_store
    checkpoint_router_module._file_snapshot_store = None
    yield
    checkpoint_router_module._file_snapshot_store = saved


@pytest.fixture
async def async_client() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=ASGITransport(app=build_minimal_app("checkpoint")),
        base_url="http://testserver",
        headers={"Content-Type": "application/json"},
        timeout=60.0,
    ) as client:
        yield client


@pytest.fixture
def store(tmp_path: Path) -> LocalFileSnapshotStore:
    return LocalFileSnapshotStore(storage_path=tmp_path / "local_snapshots")


async def _create(async_client: httpx.AsyncClient, store: object, working_dir: str) -> httpx.Response:
    with patch(
        "myrm_agent_harness.agent.file_snapshot.create_file_snapshot_store",
        new_callable=AsyncMock,
        return_value=store,
    ):
        return await async_client.post(_CREATE, json={"working_dir": working_dir, "description": "by hand"})


async def test_a_missing_workspace_answers_422_with_its_code(
    async_client: httpx.AsyncClient, store: LocalFileSnapshotStore, tmp_path: Path
) -> None:
    response = await _create(async_client, store, str(tmp_path / "gone"))

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "workspace_missing"
    assert "does not exist" in detail["message"]


async def test_the_home_directory_answers_422_with_its_code(
    async_client: httpx.AsyncClient, store: LocalFileSnapshotStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))

    response = await _create(async_client, store, str(home))

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "workspace_root_or_home"


async def test_the_filesystem_root_answers_422_with_the_same_code(
    async_client: httpx.AsyncClient, store: LocalFileSnapshotStore, tmp_path: Path
) -> None:
    response = await _create(async_client, store, tmp_path.anchor)

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "workspace_root_or_home"


async def test_a_workspace_with_too_many_files_answers_422_with_its_code_and_the_limit(
    async_client: httpx.AsyncClient, store: LocalFileSnapshotStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    for name in ("a.txt", "b.txt"):
        (workspace / name).write_text("x")
    monkeypatch.setattr(workspace_admission, "MAX_FILE_COUNT", 1)

    response = await _create(async_client, store, str(workspace))

    assert response.status_code == 422
    assert response.json()["detail"] == {
        "code": "workspace_too_many_files",
        "message": "Workspace exceeds file count limit (1)",
    }


async def test_a_refused_workspace_takes_no_snapshot(
    async_client: httpx.AsyncClient, store: LocalFileSnapshotStore, tmp_path: Path
) -> None:
    await _create(async_client, store, str(tmp_path / "gone"))

    assert list((tmp_path / "local_snapshots").iterdir()) == []


async def test_a_workspace_the_store_takes_still_answers_200(
    async_client: httpx.AsyncClient, store: LocalFileSnapshotStore, tmp_path: Path
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "app.py").write_text("v1\n")

    response = await _create(async_client, store, str(workspace))

    assert response.status_code == 200
    assert response.json()["success"] is True


@pytest.mark.parametrize("fault", [RuntimeError("git failure"), ValueError("not a refusal"), OSError("disk full")])
async def test_a_fault_of_the_store_still_answers_500(async_client: httpx.AsyncClient, fault: Exception) -> None:
    broken = AsyncMock()
    broken.take_snapshot = AsyncMock(side_effect=fault)

    response = await _create(async_client, broken, "/ws")

    assert response.status_code == 500
    assert response.json()["detail"] == "Failed to create file snapshot"
