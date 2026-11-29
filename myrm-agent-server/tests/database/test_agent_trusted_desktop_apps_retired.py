"""Existing databases lose ``agents.trusted_desktop_apps``; fresh ones never keep it and the statements stay idempotent."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.database import migrations
from app.database.models import Agent, Base

_COLUMN = "trusted_desktop_apps"
_ADD = f"ALTER TABLE agents ADD COLUMN {_COLUMN} JSON"
_DROP = f"ALTER TABLE agents DROP COLUMN {_COLUMN}"
_FULL_INDEXES = list(migrations.INDEX_STATEMENTS)
# An upgrading database already recorded every index statement that precedes the drop.
_RELEASED_INDEXES = _FULL_INDEXES[: _FULL_INDEXES.index(_DROP)]
# A database that last started before the column existed recorded only the statements ahead of the ADD.
_BEFORE_ADD_INDEXES = _FULL_INDEXES[: _FULL_INDEXES.index(_ADD)]


async def _agent_columns(engine: AsyncEngine) -> dict[str, int]:
    """Column name -> NOT NULL flag."""
    async with engine.connect() as conn:
        return {row[1]: row[3] for row in await conn.execute(text("PRAGMA table_info(agents)"))}


async def _migrate_in_boot_order(engine: AsyncEngine) -> None:
    await migrations.run_migrations(engine)
    await migrations.create_indexes(engine)


def test_the_drop_follows_the_statement_that_added_the_column_in_the_same_list() -> None:
    # The migration list runs before the index list, so a drop there would run before the ADD of a database that has
    # not run it yet and the column would come back.
    assert _FULL_INDEXES.index(_ADD) < _FULL_INDEXES.index(_DROP)
    assert _DROP not in migrations.MIGRATION_STATEMENTS


@pytest.mark.asyncio
async def test_an_upgrading_database_loses_the_column_keeps_its_agents_and_accepts_new_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'upgrading.db'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            # The shape of an upgrading database: the table still carries a NOT NULL column the model does not map.
            await conn.execute(text(f"ALTER TABLE agents ADD COLUMN {_COLUMN} JSON NOT NULL DEFAULT '[]'"))
        monkeypatch.setattr(migrations, "INDEX_STATEMENTS", _RELEASED_INDEXES)
        await _migrate_in_boot_order(engine)
        assert (await _agent_columns(engine))[_COLUMN] == 1

        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions.begin() as session:
            session.add(Agent(id="legacy-agent", name="Kept name", description="Kept description"))
        async with engine.begin() as conn:
            await conn.execute(
                text(f"UPDATE agents SET {_COLUMN} = :apps WHERE id = 'legacy-agent'"), {"apps": '[{"name": "SAP GUI"}]'}
            )

        monkeypatch.setattr(migrations, "INDEX_STATEMENTS", _FULL_INDEXES)
        await _migrate_in_boot_order(engine)

        assert _COLUMN not in await _agent_columns(engine)
        async with sessions.begin() as session:
            session.add(Agent(id="new-agent", name="New name"))
        async with sessions() as session:
            names = {agent.id: agent.name for agent in (await session.execute(select(Agent))).scalars()}
        assert names == {"legacy-agent": "Kept name", "new-agent": "New name"}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_database_that_never_ran_the_add_ends_without_the_column(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'before_the_add.db'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        monkeypatch.setattr(migrations, "INDEX_STATEMENTS", _BEFORE_ADD_INDEXES)
        await _migrate_in_boot_order(engine)
        assert _COLUMN not in await _agent_columns(engine)

        # The ADD runs again on this start and the drop that follows it in the same list removes what it added.
        monkeypatch.setattr(migrations, "INDEX_STATEMENTS", _FULL_INDEXES)
        await _migrate_in_boot_order(engine)

        assert _COLUMN not in await _agent_columns(engine)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_new_database_never_keeps_the_column_and_the_statements_stay_idempotent(tmp_path: Path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'fresh.db'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        await _migrate_in_boot_order(engine)
        await _migrate_in_boot_order(engine)

        assert _COLUMN not in await _agent_columns(engine)
        assert _COLUMN not in {column.name for column in Agent.__table__.columns}
    finally:
        await engine.dispose()
