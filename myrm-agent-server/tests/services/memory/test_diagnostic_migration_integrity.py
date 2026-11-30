"""Unit tests for the Memory Doctor migration integrity check.

[INPUT]
app.database.migrations::MIGRATION_STATEMENTS (POS: 内置迁移清单)
app.services.memory.diagnostics.diagnostic.diagnostic_migration_integrity (POS: 单用户记忆迁移完整性检查)

[OUTPUT]
Coverage for how the check reads the ledger rows the migration engine writes (plain, baselined and skipped ones),
a ledger that cannot be read, a ledger behind or ahead of the manifest, and the timed probe built on the check.
"""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.database.migrations import MIGRATION_STATEMENTS
from app.services.memory.diagnostics.diagnostic.diagnostic_migration_integrity import (
    inspect_migration_integrity,
    run_migration_integrity_probe,
)

_VERSION = 5


def _checksum(sql: str) -> str:
    return hashlib.sha256(sql.encode("utf-8")).hexdigest()


@pytest.fixture
async def bare_database() -> AsyncIterator[AsyncSession]:
    """A session on a database that has no migration ledger table."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with AsyncSession(engine) as session:
        yield session
    await engine.dispose()


@pytest.fixture
async def ledger(bare_database: AsyncSession) -> AsyncSession:
    """The same database after a start that recorded every released statement with its own checksum."""
    await bare_database.execute(
        text("CREATE TABLE _schema_migrations (version INTEGER PRIMARY KEY, checksum VARCHAR(64) NOT NULL)")
    )
    await bare_database.execute(
        text("INSERT INTO _schema_migrations (version, checksum) VALUES (:v, :c)"),
        [{"v": version, "c": _checksum(sql)} for version, sql in enumerate(MIGRATION_STATEMENTS)],
    )
    return bare_database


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


async def test_unreadable_ledger_is_critical(bare_database: AsyncSession) -> None:
    check = await inspect_migration_integrity(bare_database)

    assert check.status == "critical"
    assert check.evidence.startswith("Migration state inspection failed")
    assert check.repair_actions == ["review_storage_config", "run_diagnostics"]


@pytest.mark.parametrize(
    ("change", "counts"),
    [
        (f"DELETE FROM _schema_migrations WHERE version = {_VERSION}", "pending=1, unknown=0"),
        (f"INSERT INTO _schema_migrations (version, checksum) VALUES ({len(MIGRATION_STATEMENTS)}, 'x')", "pending=0, unknown=1"),
    ],
    ids=["a_statement_this_database_never_ran", "a_statement_this_build_no_longer_carries"],
)
async def test_ledger_behind_or_ahead_of_the_manifest_is_a_warning(ledger: AsyncSession, change: str, counts: str) -> None:
    await ledger.execute(text(change))

    check = await inspect_migration_integrity(ledger)

    assert check.status == "warning"
    assert f"drifted=0, {counts}" in check.evidence
    assert check.repair_actions == ["run_diagnostics"]


async def test_probe_reports_the_check_with_its_duration(ledger: AsyncSession) -> None:
    probe = await run_migration_integrity_probe(ledger)

    assert (probe.id, probe.status) == ("migration_integrity", "ready")
    assert probe.duration_ms is not None
    assert probe.duration_ms >= 0
