"""A statement skipped because its effect was already in place keeps its own checksum in the ledger.

Later starts compare that row like any other: silent while the statement is unchanged, reported once it is edited.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from myrm_agent_harness.utils.db.migration_engine import (
    MigrationStatement,
    StatefulMigrationEngine,
    ledger_checksum_matches,
)

_ENGINE_LOGGER = "myrm_agent_harness.utils.db.migration_engine"
_MODIFIED = "has been modified after being applied"
_ADD_COLUMN = "ALTER TABLE tasks ADD COLUMN mode TEXT"


@pytest.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    yield engine
    await engine.dispose()


def _statements(repeat: str = _ADD_COLUMN) -> list[MigrationStatement]:
    """V1 adds the column and V2 asks for it again, so V2 is skipped as a duplicate column."""
    return [
        MigrationStatement(version=0, sql="CREATE TABLE tasks (id INTEGER PRIMARY KEY)"),
        MigrationStatement(version=1, sql=_ADD_COLUMN),
        MigrationStatement(version=2, sql=repeat),
    ]


async def _recorded_checksum(engine: AsyncEngine, version: int) -> str:
    async with engine.connect() as conn:
        result = await conn.execute(text("SELECT checksum FROM _schema_migrations WHERE version = :v"), {"v": version})
        return str(result.scalar_one())


async def test_unchanged_skipped_statement_is_not_reported_on_the_next_start(
    engine: AsyncEngine, caplog: pytest.LogCaptureFixture
) -> None:
    runner = StatefulMigrationEngine(engine)
    first = await runner.run_migrations(_statements())
    assert (first.applied_count, first.skipped_count, first.failed_count) == (2, 1, 0)
    assert (await _recorded_checksum(engine, 2)).startswith("idempotent:")

    with caplog.at_level(logging.WARNING, logger=_ENGINE_LOGGER):
        second = await runner.run_migrations(_statements())

    assert second.skipped_count == 3
    assert _MODIFIED not in caplog.text


async def test_edited_skipped_statement_is_still_reported(
    engine: AsyncEngine, caplog: pytest.LogCaptureFixture
) -> None:
    runner = StatefulMigrationEngine(engine)
    await runner.run_migrations(_statements())

    with caplog.at_level(logging.WARNING, logger=_ENGINE_LOGGER):
        await runner.run_migrations(_statements(repeat=f"{_ADD_COLUMN} DEFAULT 'safe'"))

    assert f"Migration V2 {_MODIFIED}" in caplog.text


@pytest.mark.parametrize(
    ("recorded", "expected", "matches"),
    [
        ("abc", "abc", True),
        ("abc", "xyz", False),
        ("idempotent:abc", "abc", True),
        ("idempotent:abc", "xyz", False),
        ("baselined:whatever", "abc", True),
    ],
)
def test_ledger_checksum_matches_reads_the_marks_the_engine_writes(recorded: str, expected: str, matches: bool) -> None:
    assert ledger_checksum_matches(recorded, expected) is matches
