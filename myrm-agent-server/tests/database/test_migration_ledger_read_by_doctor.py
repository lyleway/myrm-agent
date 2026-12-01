"""The Memory Doctor reads the migration ledger the engine really wrote.

``tests/services/memory/test_diagnostic_migration_integrity.py`` builds ledger rows by hand; here ``run_migrations`` over
the shipped manifest writes the ledger, in the kinds a start writes (baselined, applied, skipped as already in place),
so the engine that writes the ledger and the Doctor that reads it cannot drift apart unnoticed. The tests that need an
edited or a missing statement change that one row of the written ledger and nothing else.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from app.database import migrations
from app.database.models import Base
from app.schemas.memory.command_center import MemoryCommandDoctorCheck
from app.services.memory.diagnostics.diagnostic.diagnostic_migration_integrity import inspect_migration_integrity

_COLUMN_STATEMENT = "kanban_tasks ADD COLUMN external_permission_mode"
# Captured once: the tests swap the manifest for a prefix of it and back.
_FULL_LIST = list(migrations.MIGRATION_STATEMENTS)
_ADDED_AT = next(i for i, stmt in enumerate(_FULL_LIST) if _COLUMN_STATEMENT in stmt)
_ENGINE_LOGGER = "myrm_agent_harness.utils.db.migration_engine"
_EDIT_WARNING = "has been modified after being applied"


def _checksum(sql: str) -> str:
    return hashlib.sha256(sql.encode("utf-8")).hexdigest()


async def _run(engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, statements: list[str]) -> None:
    monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", statements)
    await migrations.run_migrations(engine)


async def _ledger(engine: AsyncEngine) -> dict[int, str]:
    async with engine.connect() as conn:
        rows = await conn.execute(text("SELECT version, checksum FROM _schema_migrations"))
        return {int(version): str(checksum) for version, checksum in rows}


async def _doctor(engine: AsyncEngine) -> MemoryCommandDoctorCheck:
    async with AsyncSession(engine) as session:
        return await inspect_migration_integrity(session)


async def _record(engine: AsyncEngine, checksum: str | None) -> None:
    """Make the ledger hold ``checksum`` for the column statement, or forget the statement when it is None."""
    async with engine.begin() as conn:
        if checksum is None:
            await conn.execute(text("DELETE FROM _schema_migrations WHERE version = :v"), {"v": _ADDED_AT})
        else:
            await conn.execute(
                text("UPDATE _schema_migrations SET checksum = :c WHERE version = :v"), {"c": checksum, "v": _ADDED_AT}
            )


@pytest_asyncio.fixture
async def database(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    """The models' schema, as a database an older release left before the column statement existed."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'app.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # An upgrading database still carries the message_filter_config table that a later migration alters.
        await conn.execute(text("CREATE TABLE message_filter_config (id INTEGER PRIMARY KEY, pii_mode VARCHAR(50))"))
        await conn.execute(text("ALTER TABLE kanban_tasks DROP COLUMN external_permission_mode"))
    yield engine
    await engine.dispose()


async def _upgrade(engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch) -> None:
    """The older release recorded everything before the column statement; this release's start runs the rest."""
    await _run(engine, monkeypatch, _FULL_LIST[:_ADDED_AT])
    await _run(engine, monkeypatch, _FULL_LIST)


async def test_the_ledger_an_upgrade_writes_reads_ready(database: AsyncEngine, monkeypatch: pytest.MonkeyPatch) -> None:
    await _upgrade(database, monkeypatch)

    ledger = await _ledger(database)
    assert ledger[0].startswith("baselined:")
    assert ledger[_ADDED_AT] == _checksum(_FULL_LIST[_ADDED_AT])
    check = await _doctor(database)
    assert check.status == "ready", check.evidence
    assert f"checked {len(_FULL_LIST)} applied" in check.evidence
    assert "drifted=0, pending=0, unknown=0" in check.evidence


async def test_a_statement_skipped_as_already_in_place_reads_ready_and_later_starts_stay_quiet(
    database: AsyncEngine, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    await _upgrade(database, monkeypatch)
    # The column is there now, so a start that has no record of its statement finds it already in place.
    await _record(database, None)
    await _run(database, monkeypatch, _FULL_LIST)
    assert (await _ledger(database))[_ADDED_AT] == "idempotent:" + _checksum(_FULL_LIST[_ADDED_AT])

    with caplog.at_level(logging.WARNING, logger=_ENGINE_LOGGER):
        await _run(database, monkeypatch, _FULL_LIST)

    assert _EDIT_WARNING not in caplog.text
    assert await migrations.has_pending_migrations(database) is False
    check = await _doctor(database)
    assert check.status == "ready", check.evidence
    assert "drifted=0" in check.evidence


@pytest.mark.parametrize("mark", ["", "idempotent:"], ids=["applied_row", "skipped_row"])
async def test_an_edited_statement_is_reported_by_the_engine_and_the_doctor(
    database: AsyncEngine, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, mark: str
) -> None:
    await _upgrade(database, monkeypatch)
    await _record(database, mark + _checksum("ALTER TABLE chats ADD COLUMN edited_since INTEGER"))

    with caplog.at_level(logging.WARNING, logger=_ENGINE_LOGGER):
        await _run(database, monkeypatch, _FULL_LIST)

    assert f"Migration V{_ADDED_AT} {_EDIT_WARNING}" in caplog.text
    check = await _doctor(database)
    assert check.status == "critical", check.evidence
    assert "drifted=1" in check.evidence


async def test_a_released_statement_the_ledger_lacks_is_pending_until_the_next_start_records_it(
    database: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _upgrade(database, monkeypatch)
    await _record(database, None)

    before = await _doctor(database)
    assert before.status == "warning", before.evidence
    assert "pending=1" in before.evidence

    await _run(database, monkeypatch, _FULL_LIST)
    assert (await _doctor(database)).status == "ready"
