"""A channel's credentials reach the running gateway whether they are saved alone or inside a sync batch.

A single save reloads the channel in its own route. A sync batch stores the same row through the same service, so it has
to apply the credentials too; otherwise the running channel keeps the old ones until the next restart.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.database.connection import get_session
from app.database.models import ConfigAuditLog, UserConfig
from app.schemas.config import ConfigSyncResponse
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="config")
client = TestClient(app)

_RELOAD = "app.services.channels.credential_reload.reload_channel_credentials"
_TELEGRAM = {"botToken": "telegram-token"}
_SLACK = {"botToken": "slack-token"}


@pytest.fixture(autouse=True)
async def clean_config_tables() -> AsyncIterator[None]:
    async def wipe() -> None:
        async with get_session() as session:
            await session.execute(delete(ConfigAuditLog))
            await session.execute(delete(UserConfig))
            await session.commit()

    await wipe()
    yield
    await wipe()


@pytest.fixture
def reload_mock() -> Iterator[AsyncMock]:
    with patch(_RELOAD, new_callable=AsyncMock) as mock:
        yield mock


def _change(key: str, value: Mapping[str, object], *, expected_version: str | None = None) -> dict[str, object]:
    change: dict[str, object] = {"key": key, "value": value, "timestamp": 1}
    if expected_version is not None:
        change["expectedVersion"] = expected_version
    return change


def _sync(*changes: dict[str, object]) -> ConfigSyncResponse:
    response = client.post("/api/v1/config/sync", json={"changes": list(changes), "deviceId": "device-a"})
    assert response.status_code == 200
    return ConfigSyncResponse.model_validate(response.json())


def _reloaded_keys(reload_mock: AsyncMock) -> list[str]:
    return [call.args[0] for call in reload_mock.await_args_list]


async def test_a_single_save_reloads_the_channel(reload_mock: AsyncMock) -> None:
    response = client.put("/api/v1/config/telegramCredentials", json={"value": _TELEGRAM, "deviceId": "device-a"})

    assert response.status_code == 200
    assert _reloaded_keys(reload_mock) == ["telegramCredentials"]


async def test_a_sync_batch_reloads_every_channel_whose_credentials_it_saved(reload_mock: AsyncMock) -> None:
    result = _sync(
        _change("telegramCredentials", _TELEGRAM),
        _change("personalSettings", {"enableMemory": True}),
        _change("slackCredentials", _SLACK),
    )

    assert result.success is True
    assert set(result.new_versions) == {"telegramCredentials", "personalSettings", "slackCredentials"}
    assert _reloaded_keys(reload_mock) == ["telegramCredentials", "slackCredentials"]


async def test_a_sync_batch_without_credentials_reloads_no_channel(reload_mock: AsyncMock) -> None:
    result = _sync(_change("personalSettings", {"enableMemory": True}))

    assert result.success is True
    reload_mock.assert_not_awaited()


async def test_credentials_that_lose_a_version_conflict_are_not_applied(reload_mock: AsyncMock) -> None:
    created = client.put("/api/v1/config/telegramCredentials", json={"value": _TELEGRAM, "deviceId": "device-a"})
    stale_version = created.json()["version"]
    client.put("/api/v1/config/telegramCredentials", json={"value": {"botToken": "newer"}, "deviceId": "device-b"})
    reload_mock.reset_mock()

    result = _sync(_change("telegramCredentials", {"botToken": "stale"}, expected_version=stale_version))

    assert result.success is False
    assert result.conflicts == ["telegramCredentials"]
    reload_mock.assert_not_awaited()


async def test_a_channel_that_fails_to_swap_neither_fails_the_sync_nor_skips_the_others(reload_mock: AsyncMock) -> None:
    reload_mock.side_effect = [RuntimeError("swap failed"), None]

    result = _sync(_change("telegramCredentials", _TELEGRAM), _change("slackCredentials", _SLACK))

    assert result.success is True
    assert set(result.new_versions) == {"telegramCredentials", "slackCredentials"}
    assert _reloaded_keys(reload_mock) == ["telegramCredentials", "slackCredentials"]
