"""A config value comes back under the names the client wrote it with.

[INPUT]
app.api.config.routes.crud (save, batch sync, rollback, read) on the real ORM tables
app.api.config.routes.support::_validate_config_value
app.schemas.config::OMNI_CONFIG_MODELS

[OUTPUT]
That for every key that has a model, validating what a client writes returns it unchanged, and that the web fetch
escalation settings, whose fields carry aliases, are stored and returned under those aliases by a save, a batch sync and
a rollback, whichever spelling the writer used.

[POS]
Real routes on the shared test database. The settings page reads ``jinaApiKey`` and ``sessionCap``: a value stored under the
field names (``jina_api_key``, ``session_cap``) shows there as empty, and the page's next edit saves the empty values over it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.api.config.routes.support import _validate_config_value
from app.database.connection import get_session
from app.database.models import ConfigAuditLog, UserConfig
from app.schemas.config import OMNI_CONFIG_MODELS
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="config")
client = TestClient(app)

_KEY = "webFetchEscalation"
_URL = f"/api/v1/config/{_KEY}"

# Every field that carries an alias, set away from its default.
_BY_ALIAS: dict[str, object] = {
    "enabled": True,
    "jinaApiKey": "jina-key",
    "firecrawl": {
        "inheritFromSearch": False,
        "api_key": "fc-key",
        "apiBase": "https://fc.example.test",
        "networkIsolationConfirmed": True,
    },
    "sessionCap": 20,
}

_BY_FIELD_NAME: dict[str, object] = {
    "enabled": True,
    "jina_api_key": "jina-key",
    "firecrawl": {
        "inherit_from_search": False,
        "api_key": "fc-key",
        "api_base": "https://fc.example.test",
        "network_isolation_confirmed": True,
    },
    "session_cap": 20,
}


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


def _stored() -> dict[str, object]:
    response = client.get(_URL)
    assert response.status_code == 200, response.text
    value: dict[str, object] = response.json()["value"]
    return value


@pytest.mark.parametrize("config_key", sorted(OMNI_CONFIG_MODELS))
def test_what_a_client_writes_to_a_key_with_a_model_is_what_validation_returns(config_key: str) -> None:
    written = OMNI_CONFIG_MODELS[config_key].model_validate({}).model_dump(by_alias=True)

    assert _validate_config_value(config_key, written, operation="set") == written


def test_a_saved_value_is_returned_under_the_names_it_was_written_with() -> None:
    saved = client.put(_URL, json={"value": _BY_ALIAS, "deviceId": "page"})

    assert saved.status_code == 200, saved.text
    assert saved.json()["value"] == _BY_ALIAS
    assert _stored() == _BY_ALIAS


def test_field_names_are_accepted_and_stored_under_the_aliases() -> None:
    saved = client.put(_URL, json={"value": _BY_FIELD_NAME, "deviceId": "script"})

    assert saved.status_code == 200, saved.text
    assert _stored() == _BY_ALIAS


def test_a_batch_sync_stores_the_value_under_the_aliases() -> None:
    change = {"key": _KEY, "value": _BY_FIELD_NAME, "expectedVersion": None, "timestamp": 1}

    synced = client.post("/api/v1/config/sync", json={"changes": [change], "deviceId": "page"})

    assert synced.status_code == 200, synced.text
    assert _stored() == _BY_ALIAS


def test_a_rollback_restores_the_earlier_value_under_the_aliases() -> None:
    first = client.put(_URL, json={"value": _BY_ALIAS, "deviceId": "page"}).json()
    later = {**_BY_ALIAS, "jinaApiKey": "other-key", "sessionCap": 7}
    assert client.put(_URL, json={"value": later, "deviceId": "page"}).status_code == 200

    rolled_back = client.post(f"{_URL}/rollback/{first['version']}?device_id=page")

    assert rolled_back.status_code == 200, rolled_back.text
    assert rolled_back.json()["value"] == _BY_ALIAS
    assert _stored() == _BY_ALIAS
