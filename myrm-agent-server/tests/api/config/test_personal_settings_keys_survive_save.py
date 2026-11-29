"""What is saved into ``personalSettings`` is what a reload, and the code that reads it, gets back.

[INPUT]
app.api.config.routes.crud (PUT /config/{key}, POST /config/sync)
app.schemas.personal_settings::PersonalSettingsConfigValue
app.core.channel_bridge.config_parsers::extract_session_policy

[OUTPUT]
That the settings the screen persists inside ``personalSettings`` but that no server field covered (memory recall before
compaction, idle approval alerts, privacy routing) come back after a save, that a save which leaves them out reads back the
defaults the screen itself starts from, and that the IM session policy the channels read survives a save.

[POS]
Real routes on the shared test database. A save stores the value schema's dump, so a key the schema does not declare is gone
the next time the page loads and the screen shows its default again, and gone for the server code that reads it too.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.channels.types import SessionPolicy, SessionResetMode
from app.core.channel_bridge.config_parsers import extract_session_policy
from app.database.connection import get_session
from app.database.models import ConfigAuditLog, UserConfig
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="config")
client = TestClient(app)

_KEY = "personalSettings"
_URL = f"/api/v1/config/{_KEY}"

# Each value is set away from the default the screen starts from.
_SAVED_BY_THE_SCREEN: dict[str, object] = {
    "preCompactEnabled": False,
    "preCompactBudgetTokens": 900,
    "enableIdleApprovalNotification": False,
    "approvalNotificationSound": False,
    "privacyRouting": {
        "localModel": "qwen3:8b",
        "localBaseUrl": "http://127.0.0.1:11434/v1",
        "s2Strategy": "local",
        "s3Strategy": "block",
        "localFallback": "force_redact_cloud",
    },
}

# ``DEFAULT_PERSONAL_SETTINGS`` in the screen's services/config/types.ts; it has no default routing.
_SCREEN_DEFAULTS: dict[str, object] = {
    "preCompactEnabled": True,
    "preCompactBudgetTokens": 1500,
    "enableIdleApprovalNotification": True,
    "approvalNotificationSound": True,
    "privacyRouting": None,
}


def _save_with_put(value: dict[str, object]) -> None:
    response = client.put(_URL, json={"value": value, "deviceId": "page"})
    assert response.status_code == 200, response.text


def _save_with_sync(value: dict[str, object]) -> None:
    change = {"key": _KEY, "value": value, "expectedVersion": None, "timestamp": 1}
    response = client.post("/api/v1/config/sync", json={"changes": [change], "deviceId": "page"})
    assert response.status_code == 200, response.text
    assert response.json()["success"] is True, response.text


def _stored() -> dict[str, object]:
    """The whole value a page that loads now reads."""
    response = client.get(_URL)
    assert response.status_code == 200, response.text
    stored: dict[str, object] = response.json()["value"]
    return stored


def _reloaded(keys: dict[str, object]) -> dict[str, object]:
    """What a page that loads now reads for ``keys``."""
    stored = _stored()
    return {key: stored.get(key) for key in keys}


@pytest.fixture(autouse=True)
async def clean_config_rows() -> AsyncIterator[None]:
    async def wipe() -> None:
        async with get_session() as session:
            await session.execute(delete(ConfigAuditLog).where(ConfigAuditLog.config_key == _KEY))
            await session.execute(delete(UserConfig).where(UserConfig.config_key == _KEY))
            await session.commit()

    await wipe()
    yield
    await wipe()


@pytest.mark.parametrize("save", [_save_with_put, _save_with_sync], ids=["PUT /config/{key}", "POST /config/sync"])
def test_a_reload_reads_what_the_screen_saved(save: Callable[[dict[str, object]], None]) -> None:
    save({"enableMemory": True, **_SAVED_BY_THE_SCREEN})

    assert _reloaded(_SAVED_BY_THE_SCREEN) == _SAVED_BY_THE_SCREEN


def test_a_save_that_leaves_them_out_reads_back_the_defaults_the_screen_starts_from() -> None:
    _save_with_sync({"enableMemory": True})

    assert _reloaded(_SCREEN_DEFAULTS) == _SCREEN_DEFAULTS


# No screen writes the policy, so the routes are the only way in. Every field is set away from the reader's default.
_SAVED_SESSION_POLICY: dict[str, object] = {
    "mode": "idle",
    "dailyResetHour": 6,
    "idleMinutes": 45,
    "notifyOnReset": False,
}


@pytest.mark.parametrize("save", [_save_with_put, _save_with_sync], ids=["PUT /config/{key}", "POST /config/sync"])
def test_the_channels_read_the_session_policy_that_was_saved(save: Callable[[dict[str, object]], None]) -> None:
    save({"enableMemory": True, "sessionPolicy": _SAVED_SESSION_POLICY})

    assert extract_session_policy(_stored()) == SessionPolicy(
        mode=SessionResetMode.IDLE, daily_reset_hour=6, idle_minutes=45, notify_on_reset=False
    )


def test_a_save_without_a_session_policy_leaves_the_channels_on_the_built_in_one() -> None:
    _save_with_sync({"enableMemory": True})

    assert extract_session_policy(_stored()) == SessionPolicy()
