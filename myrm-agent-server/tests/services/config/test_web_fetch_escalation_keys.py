"""Stored web fetch escalation settings keyed by field name are rewritten under the aliases the settings page reads, once.

[INPUT]
app.services.config.web_fetch_escalation_keys::migrate_web_fetch_escalation_keys
app.services.config.service::ConfigService/_encrypt_if_sensitive

[OUTPUT]
That a row stored under the field names comes out under the aliases with every value kept and stays sealed, that a second
run and a row already under the aliases write nothing, that an absent row is not created, that a row sealed under a lost
key and a row the model rejects are left alone, and that a save landing after the read is not overwritten.

[POS]
Real ORM tables on an in-memory database with a local-mode encryption service, read back through the real ``ConfigService``.
"""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncGenerator

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.database.models import Base, UserConfig
from app.schemas.config import ConfigRecord
from app.services.config import service
from app.services.config.encryption import ConfigEncryptionService
from app.services.config.service import ConfigService, VersionConflictError
from app.services.config.web_fetch_escalation_keys import migrate_web_fetch_escalation_keys

_KEY = "webFetchEscalation"

# A row keyed by field name: every field that carries an alias, set away from its default.
_BY_FIELD_NAME: dict[str, object] = {
    "enabled": True,
    "jina_api_key": "jina-secret",
    "firecrawl": {
        "inherit_from_search": False,
        "api_key": "fc-secret",
        "api_base": "https://fc.example.test",
        "network_isolation_confirmed": True,
    },
    "session_cap": 20,
}

_BY_ALIAS: dict[str, object] = {
    "enabled": True,
    "jinaApiKey": "jina-secret",
    "firecrawl": {
        "inheritFromSearch": False,
        "api_key": "fc-secret",
        "apiBase": "https://fc.example.test",
        "networkIsolationConfirmed": True,
    },
    "sessionCap": 20,
}


def _local_encryption() -> ConfigEncryptionService:
    return ConfigEncryptionService(encryption_key=os.urandom(32), is_sandbox=False, is_local=True)


@pytest.fixture
async def sessions(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    encryption = _local_encryption()
    monkeypatch.setattr(service, "get_session_factory", lambda: factory)
    monkeypatch.setattr(service, "get_encryption_service", lambda: encryption)
    yield factory
    await engine.dispose()


async def _store(sessions: async_sessionmaker[AsyncSession], value: dict[str, object]) -> None:
    stored, encrypted = service._encrypt_if_sensitive(_KEY, value)
    db_value = {"_cipher": stored} if encrypted else value
    async with sessions() as db:
        db.add(
            UserConfig(
                id="id-row", config_key=_KEY, config_value=db_value, is_encrypted=encrypted, version="1_0", last_device_id="d"
            )
        )
        await db.commit()


async def _raw_row(sessions: async_sessionmaker[AsyncSession]) -> UserConfig:
    async with sessions() as db:
        row = await db.get(UserConfig, "id-row")
    assert row is not None
    return row


async def _stored_value() -> dict[str, object]:
    record = await ConfigService().get(_KEY)
    assert record is not None
    return record.value


async def _stored_version() -> str:
    record = await ConfigService().get(_KEY)
    assert record is not None
    return record.version


async def test_a_row_keyed_by_field_name_is_rewritten_under_the_aliases_with_every_value_kept(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await _store(sessions, _BY_FIELD_NAME)

    assert await migrate_web_fetch_escalation_keys() is True

    assert await _stored_value() == _BY_ALIAS


async def test_the_rewritten_row_stays_sealed(sessions: async_sessionmaker[AsyncSession]) -> None:
    await _store(sessions, _BY_FIELD_NAME)

    await migrate_web_fetch_escalation_keys()

    row = await _raw_row(sessions)
    assert row.is_encrypted
    assert "jina-secret" not in str(row.config_value)
    assert "fc-secret" not in str(row.config_value)


async def test_a_row_missing_fields_gets_their_defaults_under_the_aliases(sessions: async_sessionmaker[AsyncSession]) -> None:
    await _store(sessions, {"jina_api_key": "jina-secret"})

    assert await migrate_web_fetch_escalation_keys() is True

    assert await _stored_value() == {
        "enabled": False,
        "jinaApiKey": "jina-secret",
        "firecrawl": {"inheritFromSearch": True, "api_key": None, "apiBase": None, "networkIsolationConfirmed": False},
        "sessionCap": 5,
    }


async def test_a_second_run_writes_nothing(sessions: async_sessionmaker[AsyncSession]) -> None:
    await _store(sessions, _BY_FIELD_NAME)
    assert await migrate_web_fetch_escalation_keys() is True
    version = await _stored_version()

    assert await migrate_web_fetch_escalation_keys() is False

    assert await _stored_version() == version


async def test_a_row_already_under_the_aliases_is_not_written(sessions: async_sessionmaker[AsyncSession]) -> None:
    await _store(sessions, _BY_ALIAS)
    version = await _stored_version()

    assert await migrate_web_fetch_escalation_keys() is False

    assert await _stored_value() == _BY_ALIAS
    assert await _stored_version() == version


async def test_a_server_that_never_saved_the_settings_has_nothing_to_move(sessions: async_sessionmaker[AsyncSession]) -> None:
    assert await migrate_web_fetch_escalation_keys() is False

    assert await ConfigService().get(_KEY) is None


async def test_a_row_sealed_under_a_lost_key_is_left_alone(
    sessions: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    await _store(sessions, _BY_FIELD_NAME)
    replacement = _local_encryption()
    monkeypatch.setattr(service, "get_encryption_service", lambda: replacement)
    before = (await _raw_row(sessions)).config_value

    assert await migrate_web_fetch_escalation_keys() is False

    row = await _raw_row(sessions)
    assert row.config_value == before
    assert row.version == "1_0"


async def test_a_save_that_lands_after_the_read_is_not_overwritten(
    sessions: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    await _store(sessions, _BY_FIELD_NAME)
    read = await ConfigService().get(_KEY)
    assert read is not None
    stale = read.model_copy(update={"version": "0_0"})

    async def get_before_the_save(config_key: str) -> ConfigRecord:
        return stale

    monkeypatch.setattr(service.config_service, "get", get_before_the_save)

    with pytest.raises(VersionConflictError):
        await migrate_web_fetch_escalation_keys()

    assert await _stored_value() == _BY_FIELD_NAME


async def test_a_row_the_model_rejects_is_left_alone(
    sessions: async_sessionmaker[AsyncSession], caplog: pytest.LogCaptureFixture
) -> None:
    rejected = {**_BY_FIELD_NAME, "session_cap": 999}
    await _store(sessions, rejected)

    with caplog.at_level(logging.WARNING, logger="app.services.config.web_fetch_escalation_keys"):
        assert await migrate_web_fetch_escalation_keys() is False

    assert await _stored_value() == rejected
    assert await _stored_version() == "1_0"
    assert "the stored row is invalid" in caplog.text
