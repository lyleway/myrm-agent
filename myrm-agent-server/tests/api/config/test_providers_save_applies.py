"""A providers save takes effect in the running process through every route that writes it.

The platform dedup LLM and the memory managers that hold it are built from the providers config, and the x-live-search
skill is enabled once an xAI provider is present. The single save and the rollback apply a stored config; the batch sync
the settings UI saves through used to store it and leave the process on what it had built from the previous one.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.database.connection import get_session
from app.database.models import ConfigAuditLog, UserConfig
from app.schemas.config import ConfigSyncResponse
from app.services.memory.extract_retry import resolve_chat_extraction_llm as platform_dedup
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="config")
client = TestClient(app)

_ENABLE_X_LIVE = "app.core.skills.gates.x_live_search_skill_enable.maybe_enable_x_live_search_skill"
_SHUTDOWN_MANAGERS = "app.core.memory.adapters.setup.shutdown_cached_memory_managers"
_XAI = {"providers": [{"id": "xai", "name": "xAI", "apiKey": "xai-key", "isEnabled": True}], "defaultModelConfig": {}}
_OTHER = {"providers": [{"id": "openai", "name": "OpenAI", "apiKey": "openai-key", "isEnabled": True}]}


@dataclass(frozen=True)
class _Applied:
    enable_x_live: AsyncMock
    shutdown_managers: AsyncMock

    def reset(self) -> None:
        self.enable_x_live.reset_mock()
        self.shutdown_managers.reset_mock()

    def assert_applied_once(self) -> None:
        self.enable_x_live.assert_awaited_once()
        self.shutdown_managers.assert_awaited_once()

    def assert_not_applied(self) -> None:
        self.enable_x_live.assert_not_awaited()
        self.shutdown_managers.assert_not_awaited()

    def x_live_providers(self) -> object:
        """The providers list the x-live-search auto-enable was last awaited with."""
        call = self.enable_x_live.await_args
        assert call is not None
        providers: object = call.args[0]["providers"]
        return providers


@pytest.fixture(autouse=True)
async def clean_state() -> AsyncIterator[None]:
    async def wipe() -> None:
        async with get_session() as session:
            await session.execute(delete(ConfigAuditLog))
            await session.execute(delete(UserConfig))
            await session.commit()

    await wipe()
    platform_dedup.invalidate_platform_dedup_llm_cache()
    yield
    await wipe()
    platform_dedup.invalidate_platform_dedup_llm_cache()


@pytest.fixture
def applied() -> Iterator[_Applied]:
    with (
        patch(_ENABLE_X_LIVE, new_callable=AsyncMock) as enable_x_live,
        patch(_SHUTDOWN_MANAGERS, new_callable=AsyncMock) as shutdown_managers,
    ):
        yield _Applied(enable_x_live, shutdown_managers)


def _put_providers(value: Mapping[str, object]) -> str:
    response = client.put("/api/v1/config/providers", json={"value": value, "deviceId": "device-a"})
    assert response.status_code == 200
    return str(response.json()["version"])


def _sync_providers(value: Mapping[str, object], *, expected_version: str | None = None) -> ConfigSyncResponse:
    change: dict[str, object] = {"key": "providers", "value": value, "timestamp": 1}
    if expected_version is not None:
        change["expectedVersion"] = expected_version
    response = client.post("/api/v1/config/sync", json={"changes": [change], "deviceId": "device-a"})
    assert response.status_code == 200
    return ConfigSyncResponse.model_validate(response.json())


async def test_a_single_save_applies_the_providers(applied: _Applied) -> None:
    _put_providers(_XAI)

    applied.assert_applied_once()
    assert applied.x_live_providers() == _XAI["providers"]


async def test_a_rollback_applies_the_restored_providers(applied: _Applied) -> None:
    first = _put_providers(_XAI)
    _put_providers(_OTHER)
    applied.reset()

    response = client.post(f"/api/v1/config/providers/rollback/{first}?device_id=device-a")

    assert response.status_code == 200
    applied.assert_applied_once()
    assert applied.x_live_providers() == _XAI["providers"]


async def test_a_sync_batch_applies_the_providers_it_saved(applied: _Applied) -> None:
    result = _sync_providers(_XAI)

    assert result.success is True
    applied.assert_applied_once()
    assert applied.x_live_providers() == _XAI["providers"]


async def test_a_sync_batch_makes_the_platform_dedup_llm_resolve_again(applied: _Applied) -> None:
    old_lite_llm, new_lite_llm = MagicMock(name="old lite LLM"), MagicMock(name="new lite LLM")
    with patch.object(platform_dedup, "resolve_platform_dedup_llm", AsyncMock(return_value=old_lite_llm)):
        assert await platform_dedup.get_platform_dedup_llm() is old_lite_llm

    _sync_providers(_XAI)

    with patch.object(platform_dedup, "resolve_platform_dedup_llm", AsyncMock(return_value=new_lite_llm)):
        assert await platform_dedup.get_platform_dedup_llm() is new_lite_llm


async def test_a_sync_batch_without_providers_applies_nothing(applied: _Applied) -> None:
    response = client.post(
        "/api/v1/config/sync",
        json={
            "changes": [{"key": "personalSettings", "value": {"enableMemory": True}, "timestamp": 1}],
            "deviceId": "device-a",
        },
    )

    assert response.status_code == 200
    applied.assert_not_applied()


async def test_providers_that_lose_a_version_conflict_are_not_applied(applied: _Applied) -> None:
    stale_version = _put_providers(_XAI)
    _put_providers(_OTHER)
    applied.reset()

    result = _sync_providers({"providers": []}, expected_version=stale_version)

    assert result.success is False
    assert result.conflicts == ["providers"]
    applied.assert_not_applied()


async def test_a_providers_application_that_fails_does_not_fail_the_sync(applied: _Applied) -> None:
    applied.shutdown_managers.side_effect = RuntimeError("embedded store is busy")

    result = _sync_providers(_XAI)

    assert result.success is True
    assert "providers" in result.new_versions
    applied.enable_x_live.assert_awaited_once()
