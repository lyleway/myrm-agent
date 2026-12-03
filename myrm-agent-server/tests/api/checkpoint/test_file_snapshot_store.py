"""Tests for /api/checkpoint file-snapshot store selection.

Verifies the API reads the same store as SnapshotInterceptor (factory-based,
ShadowGit preferred) instead of hardcoding the local fallback store, which
would make interceptor-created snapshots invisible in Git environments.
"""

from __future__ import annotations

import asyncio
from importlib import import_module
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from httpx import ASGITransport
from myrm_agent_harness.agent.file_snapshot.local_store import LocalFileSnapshotStore
from myrm_agent_harness.agent.file_snapshot.restore_inbox import drain_restore_notifications
from myrm_agent_harness.agent.file_snapshot.types import SnapshotTrigger
from myrm_agent_harness.agent.meta_tools.file_ops.observers.snapshot_observer import scoped_message_id

from app.services.checkpoint.snapshot_effects import SnapshotEffectLedger
from app.services.checkpoint.snapshot_service import SnapshotInterceptor
from tests.support.minimal_app import build_minimal_app

checkpoint_router_module = import_module("app.api.checkpoint.router")

app = build_minimal_app("checkpoint")


@pytest.fixture(autouse=True)
def _reset_store():
    saved = checkpoint_router_module._file_snapshot_store
    checkpoint_router_module._file_snapshot_store = None
    yield
    checkpoint_router_module._file_snapshot_store = saved


@pytest.fixture(autouse=True)
def effect_ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SnapshotEffectLedger:
    """The ledger the API reads, in a temporary file."""
    ledger = SnapshotEffectLedger(tmp_path / "snapshot_effects.json")
    monkeypatch.setattr(checkpoint_router_module, "get_snapshot_effect_ledger", lambda: ledger)
    return ledger


@pytest.fixture
async def async_client() -> httpx.AsyncClient:
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Content-Type": "application/json"},
        timeout=60.0,
    ) as client:
        yield client


@pytest.mark.asyncio
async def test_get_file_snapshot_store_uses_shared_factory() -> None:
    """The store comes from create_file_snapshot_store(), not the local fallback."""
    mock_store = AsyncMock()
    with patch(
        "myrm_agent_harness.agent.file_snapshot.create_file_snapshot_store",
        new_callable=AsyncMock,
        return_value=mock_store,
    ) as mock_factory:
        store = await checkpoint_router_module._get_file_snapshot_store()

    assert store is mock_store
    mock_factory.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_file_snapshot_store_caches_instance() -> None:
    """Second call reuses the cached store instance."""
    mock_store = AsyncMock()
    with patch(
        "myrm_agent_harness.agent.file_snapshot.create_file_snapshot_store",
        new_callable=AsyncMock,
        return_value=mock_store,
    ) as mock_factory:
        await checkpoint_router_module._get_file_snapshot_store()
        await checkpoint_router_module._get_file_snapshot_store()

    mock_factory.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_file_snapshot_takes_manual_snapshot(
    async_client: httpx.AsyncClient,
) -> None:
    """POST /file-snapshot/create snapshots with MANUAL trigger and returns the id."""
    mock_store = AsyncMock()
    mock_store.take_snapshot = AsyncMock(return_value="snap-abc")
    with patch(
        "myrm_agent_harness.agent.file_snapshot.create_file_snapshot_store",
        new_callable=AsyncMock,
        return_value=mock_store,
    ):
        response = await async_client.post(
            "/api/v1/checkpoint/file-snapshot/create",
            json={"working_dir": "/ws", "description": "Before refactor"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["snapshot_id"] == "snap-abc"
    assert body["working_dir"] == "/ws"
    mock_store.take_snapshot.assert_awaited_once_with(
        working_dir="/ws",
        trigger=checkpoint_router_module.SnapshotTrigger.MANUAL,
        description="Before refactor",
    )


@pytest.mark.asyncio
async def test_create_file_snapshot_strips_description(
    async_client: httpx.AsyncClient,
) -> None:
    """Leading/trailing whitespace in the description is trimmed before persist."""
    mock_store = AsyncMock()
    mock_store.take_snapshot = AsyncMock(return_value="snap-abc")
    with patch(
        "myrm_agent_harness.agent.file_snapshot.create_file_snapshot_store",
        new_callable=AsyncMock,
        return_value=mock_store,
    ):
        response = await async_client.post(
            "/api/v1/checkpoint/file-snapshot/create",
            json={"working_dir": "/ws", "description": "  milestone  "},
        )

    assert response.status_code == 200
    mock_store.take_snapshot.assert_awaited_once_with(
        working_dir="/ws",
        trigger=checkpoint_router_module.SnapshotTrigger.MANUAL,
        description="milestone",
    )


@pytest.mark.asyncio
async def test_create_file_snapshot_propagates_store_error(
    async_client: httpx.AsyncClient,
) -> None:
    """A failing store surfaces as a 500 instead of a silent partial success."""
    mock_store = AsyncMock()
    mock_store.take_snapshot = AsyncMock(side_effect=RuntimeError("git failure"))
    with patch(
        "myrm_agent_harness.agent.file_snapshot.create_file_snapshot_store",
        new_callable=AsyncMock,
        return_value=mock_store,
    ):
        response = await async_client.post(
            "/api/v1/checkpoint/file-snapshot/create",
            json={"working_dir": "/ws"},
        )

    assert response.status_code == 500


@pytest.mark.asyncio
async def test_the_restore_notice_and_the_list_carry_the_effects_the_turn_reported_after_its_snapshot(
    async_client: httpx.AsyncClient, tmp_path: Path, effect_ledger: SnapshotEffectLedger
) -> None:
    """The restore point is stored before the turn's actions run, so its effects live in the ledger, not in it."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "app.py").write_text("v1\n")
    store = LocalFileSnapshotStore(storage_path=tmp_path / "local")
    interceptor = SnapshotInterceptor(ledger=effect_ledger)
    interceptor._store = store

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock):
        interceptor.begin_turn("chat-1", str(workspace), "turn-1", "agent-1")
        await asyncio.gather(*interceptor._background_snapshots)
        with scoped_message_id("turn-1"):
            await interceptor.before_action(
                str(workspace), "bash", {"session_id": "chat-1", "command": "psql", "external_effects": ["database"]}
            )
    (workspace / "app.py").write_text("v2\n")
    drain_restore_notifications()

    with patch(
        "myrm_agent_harness.agent.file_snapshot.create_file_snapshot_store",
        new_callable=AsyncMock,
        return_value=store,
    ):
        listing = await async_client.get("/api/v1/checkpoint/file-snapshot/list", params={"working_dir": str(workspace)})
        card = listing.json()["snapshots"][0]
        restore = await async_client.post("/api/v1/checkpoint/file-snapshot/restore", json={"snapshot_id": card["snapshot_id"]})

    assert card["external_effects"] == ["database"]
    assert restore.status_code == 200
    assert restore.json()["success"] is True
    assert (workspace / "app.py").read_text() == "v1\n"
    notice = drain_restore_notifications()
    assert notice is not None
    assert "database changes" in notice


@pytest.mark.asyncio
async def test_a_restore_point_without_effects_restores_without_the_warning(
    async_client: httpx.AsyncClient, tmp_path: Path
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "app.py").write_text("v1\n")
    store = LocalFileSnapshotStore(storage_path=tmp_path / "local")
    snapshot_id = await store.take_snapshot(str(workspace), SnapshotTrigger.EXECUTE_TERMINAL)
    (workspace / "app.py").write_text("v2\n")
    drain_restore_notifications()

    with patch(
        "myrm_agent_harness.agent.file_snapshot.create_file_snapshot_store",
        new_callable=AsyncMock,
        return_value=store,
    ):
        response = await async_client.post("/api/v1/checkpoint/file-snapshot/restore", json={"snapshot_id": snapshot_id})

    assert response.status_code == 200
    notice = drain_restore_notifications()
    assert notice is not None
    assert "database changes" not in notice
