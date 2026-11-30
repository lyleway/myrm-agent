"""Unit tests for the Memory Doctor migration integrity check.

[INPUT]
app.database.migrations::MIGRATION_STATEMENTS (POS: 内置迁移清单)
app.services.memory.diagnostics.diagnostic.diagnostic_migration_integrity (POS: 单用户记忆迁移完整性检查)

[OUTPUT]
Coverage for how the check reads the ledger rows the migration engine writes: plain, baselined and skipped ones.
"""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.database.migrations import MIGRATION_STATEMENTS
from app.services.memory.diagnostics.diagnostic.diagnostic_migration_integrity import inspect_migration_integrity

_VERSION = 5


def _checksum(sql: str) -> str:
    return hashlib.sha256(sql.encode("utf-8")).hexdigest()


@pytest.fixture
async def ledger() -> AsyncIterator[AsyncSession]:
    """A session on a database whose ledger records every released statement with its own checksum."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.execute(text("CREATE TABLE _schema_migrations (version INTEGER PRIMARY KEY, checksum VARCHAR(64) NOT NULL)"))
        for version, sql in enumerate(MIGRATION_STATEMENTS):
            await conn.execute(
                text("INSERT INTO _schema_migrations (version, checksum) VALUES (:v, :c)"), {"v": version, "c": _checksum(sql)}
            )
    async with AsyncSession(engine) as session:
        yield session
    await engine.dispose()


async def _record(session: AsyncSession, checksum: str) -> None:
    await session.execute(text("UPDATE _schema_migrations SET checksum = :c WHERE version = :v"), {"c": checksum, "v": _VERSION})


async def test_ledger_that_matches_the_manifest_is_ready(ledger: AsyncSession) -> None:
    check = await inspect_migration_integrity(ledger)

    assert check.status == "ready"
    assert "drifted=0" in check.evidence


async def test_statement_skipped_as_already_in_place_is_not_drift(ledger: AsyncSession) -> None:
    await _record(ledger, "idempotent:" + _checksum(MIGRATION_STATEMENTS[_VERSION]))

    check = await inspect_migration_integrity(ledger)

    assert check.status == "ready"
    assert "drifted=0" in check.evidence


async def test_baselined_row_is_not_compared(ledger: AsyncSession) -> None:
    await _record(ledger, "baselined:" + _checksum("a statement this build no longer carries"))

    check = await inspect_migration_integrity(ledger)

    assert check.status == "ready"


async def test_edited_statement_behind_the_skip_mark_is_drift(ledger: AsyncSession) -> None:
    await _record(ledger, "idempotent:" + _checksum("SELECT 1"))

    check = await inspect_migration_integrity(ledger)

    assert check.status == "critical"
    assert "drifted=1" in check.evidence
