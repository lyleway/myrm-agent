"""Saving a config must not lose its write to a writer that commits between its read and its first write.

``ConfigService.set`` reads the stored row for the version check and then writes the row and its audit entry. Under the
deferred-read transaction policy another writer committing in between aborts the write with SQLITE_BUSY_SNAPSHOT, which
``busy_timeout`` does not cover: ``POST /config/sync`` answers 500 and the setting is not stored. The tests run the real
transaction policy on a file database.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.database.models import ConfigAuditLog, UserConfig
from app.services.config.service import config_service
from tests.support.policy_sqlite import PolicyDb, policy_database, run_while_another_writer_commits

KEY = "chatSettings"
STORED_VERSION = "1000_0"


@pytest_asyncio.fixture
async def policy_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[PolicyDb]:
    async with policy_database(tmp_path / "config.db", monkeypatch) as db:
        monkeypatch.setattr("app.services.config.service.get_session_factory", lambda: db.factory)
        yield db


async def _stored(db: PolicyDb) -> tuple[dict[str, object], int]:
    async with db.factory() as session:
        value = (await session.execute(select(UserConfig.config_value).where(UserConfig.config_key == KEY))).scalar_one()
        audits = (await session.execute(select(ConfigAuditLog).where(ConfigAuditLog.config_key == KEY))).scalars().all()
    return value, len(audits)


@pytest.mark.asyncio
async def test_a_new_config_keeps_its_write_when_another_writer_commits_first(policy_db: PolicyDb) -> None:
    await run_while_another_writer_commits(policy_db, lambda: config_service.set(KEY, {"theme": "dark"}, "device-a"))

    assert await _stored(policy_db) == ({"theme": "dark"}, 1)


@pytest.mark.asyncio
async def test_an_update_keeps_its_write_when_another_writer_commits_first(policy_db: PolicyDb) -> None:
    async with policy_db.factory() as session:
        session.add(
            UserConfig(
                id="row-1",
                config_key=KEY,
                config_value={"theme": "light"},
                version=STORED_VERSION,
                last_device_id="device-b",
                is_encrypted=False,
            )
        )
        await session.commit()

    await run_while_another_writer_commits(
        policy_db, lambda: config_service.set(KEY, {"theme": "dark"}, "device-a", expected_version=STORED_VERSION)
    )

    assert await _stored(policy_db) == ({"theme": "dark"}, 1)
