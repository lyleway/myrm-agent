"""The migrations drop the ledger's text columns and clear failure text; rows keep their metadata, fresh databases are baselined."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.database import migrations
from app.database.models import Base

_FULL_LIST = list(migrations.MIGRATION_STATEMENTS)
# Every statement before the ledger's first change is a published one, which a database from before the change has recorded.
_LEDGER_START = next(index for index, sql in enumerate(_FULL_LIST) if "outbound_action_ledger" in sql)
_MODEL_COLUMNS = frozenset(Base.metadata.tables["outbound_action_ledger"].columns.keys())
_SUMMARY = "call me on 13812345678"
_HASH = "a" * 64
_ERROR_TEXT = "provider echoed 13812345678"


@pytest.fixture
async def legacy_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncEngine]:
    """A database created before the ledger lost its text columns, with every published migration recorded."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'legacy.db'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            # The model no longer defines these two columns; ALTER restores the layout the old model created.
            await conn.execute(text("ALTER TABLE outbound_action_ledger ADD COLUMN content_hash VARCHAR(64)"))
            await conn.execute(text("ALTER TABLE outbound_action_ledger ADD COLUMN content_summary TEXT"))
        monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", _FULL_LIST[:_LEDGER_START])
        await migrations.run_migrations(engine)
        yield engine
    finally:
        await engine.dispose()


async def _ledger_columns(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(text("PRAGMA table_info(outbound_action_ledger)"))
        return {row[1] for row in rows}


async def _ledger_rows(engine: AsyncEngine) -> dict[str, tuple[str, str | None, str, str | None]]:
    async with engine.connect() as conn:
        rows = await conn.execute(text("SELECT id, channel, target, outcome, error_detail FROM outbound_action_ledger"))
        return {row[0]: (row[1], row[2], row[3], row[4]) for row in rows}


@pytest.mark.asyncio
async def test_text_columns_drop_and_failure_text_clears_while_metadata_stays(
    legacy_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with legacy_engine.begin() as conn:
        for row_id, outcome, error_detail in (
            ("blocked-1", "blocked", "CN Mobile"),
            ("delivered-1", "delivered", None),
            ("failed-1", "failed", _ERROR_TEXT),
            ("unconfirmed-1", "unconfirmed", _ERROR_TEXT),
        ):
            await conn.execute(
                text(
                    "INSERT INTO outbound_action_ledger (id, channel, target, content_hash, content_summary, outcome, "
                    "error_detail, created_at) VALUES (:id, 'slack', '#general', :hash, :summary, :outcome, :error, "
                    "CURRENT_TIMESTAMP)"
                ),
                {"id": row_id, "hash": _HASH, "summary": _SUMMARY, "outcome": outcome, "error": error_detail},
            )

    monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", _FULL_LIST)
    await migrations.run_migrations(legacy_engine)
    await migrations.run_migrations(legacy_engine)

    assert await _ledger_columns(legacy_engine) == _MODEL_COLUMNS
    assert await _ledger_rows(legacy_engine) == {
        "blocked-1": ("slack", "#general", "blocked", "CN Mobile"),
        "delivered-1": ("slack", "#general", "delivered", None),
        "failed-1": ("slack", "#general", "failed", None),
        "unconfirmed-1": ("slack", "#general", "unconfirmed", None),
    }


@pytest.mark.asyncio
async def test_an_install_without_the_text_columns_upgrades_without_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A ledger built from the models has no text columns, so the drops find nothing: they skip quietly, nothing warns."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'upgrade.db'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", _FULL_LIST[:_LEDGER_START])
        await migrations.run_migrations(engine)

        monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", _FULL_LIST)
        with caplog.at_level(logging.WARNING):
            await migrations.run_migrations(engine)

        assert caplog.records == []
        assert await _ledger_columns(engine) == _MODEL_COLUMNS
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_database_built_from_the_models_is_baselined_and_keeps_its_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A database that already has the models' tables records every statement as baselined, so none replays."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'fresh.db'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", _FULL_LIST)
        await migrations.run_migrations(engine)

        assert await _ledger_columns(engine) == _MODEL_COLUMNS
        async with engine.connect() as conn:
            executed = await conn.execute(text("SELECT COUNT(*) FROM _schema_migrations WHERE checksum NOT LIKE 'baselined:%'"))
            assert executed.scalar_one() == 0
    finally:
        await engine.dispose()
