"""A database made before a task's external agent could be let act unasked gains the column additively: every task it
holds keeps asking, no row is rewritten and the migration can run again, whether the database is the live one or a
restored older backup. A database whose ledger skipped the column statement gets the column from ``INDEX_STATEMENTS``;
the repeat that finds the column already there is skipped, and the starts after it report nothing."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from app.core.kanban.adapters.sqlalchemy_mapping import task_to_domain
from app.database import migrations
from app.database.models import Base
from app.database.models.kanban import KanbanBoardModel, KanbanTaskModel

_COLUMN_STATEMENT = "kanban_tasks ADD COLUMN external_permission_mode"
# The column as the statement declares it: its type and its NOT NULL flag.
_COLUMN_SHAPE = ("VARCHAR(16)", 1)
# Captured once: the tests swap both lists for prefixes and rearrangements of them.
_FULL_LIST = list(migrations.MIGRATION_STATEMENTS)
_ADDED_AT = next(i for i, stmt in enumerate(_FULL_LIST) if _COLUMN_STATEMENT in stmt)
_FULL_INDEX_LIST = list(migrations.INDEX_STATEMENTS)
# The index list repeats the column statement; an existing database already recorded everything before the repeat.
_REPEATED_AT = next(i for i, stmt in enumerate(_FULL_INDEX_LIST) if _COLUMN_STATEMENT in stmt)


async def _task_columns(engine: AsyncEngine) -> dict[str, tuple[str, int]]:
    """Column name to its declared type and its NOT NULL flag."""
    async with engine.connect() as conn:
        rows = await conn.execute(text("PRAGMA table_info(kanban_tasks)"))
        return {row[1]: (row[2], row[3]) for row in rows}


async def _drop_the_column(engine: AsyncEngine) -> None:
    """Leave the task table as a database made before the column had it."""
    async with engine.begin() as conn:
        await conn.execute(text("ALTER TABLE kanban_tasks DROP COLUMN external_permission_mode"))
    assert "external_permission_mode" not in await _task_columns(engine)


async def _run_migrations(engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, statements: list[str]) -> None:
    monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", statements)
    await migrations.run_migrations(engine)


async def _create_indexes(engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, statements: list[str]) -> None:
    monkeypatch.setattr(migrations, "INDEX_STATEMENTS", statements)
    await migrations.create_indexes(engine)


@pytest_asyncio.fixture
async def database(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    """The models' schema holding one board with one task that has an external agent."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'app.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # An upgrading database still carries the message_filter_config table that a later migration alters.
        await conn.execute(text("CREATE TABLE message_filter_config (id INTEGER PRIMARY KEY, pii_mode VARCHAR(50))"))
    async with AsyncSession(engine) as session:
        session.add(KanbanBoardModel(id="b1", name="Board"))
        await session.flush()
        session.add(
            KanbanTaskModel(
                id="t1",
                board_id="b1",
                title="Made before the choice existed",
                status="backlog",
                external_agent="claude",
            )
        )
        await session.commit()
    yield engine
    await engine.dispose()


async def test_run_migrations_adds_a_column_that_leaves_every_older_task_asking(
    database: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _drop_the_column(database)

    # An upgrading user already recorded every migration that preceded this one.
    await _run_migrations(database, monkeypatch, _FULL_LIST[:_ADDED_AT])
    assert "external_permission_mode" not in await _task_columns(database)

    await _run_migrations(database, monkeypatch, _FULL_LIST)
    assert (await _task_columns(database))["external_permission_mode"] == _COLUMN_SHAPE

    # The migration is not run twice, and running it again changes nothing.
    await _run_migrations(database, monkeypatch, _FULL_LIST)
    assert (await _task_columns(database))["external_permission_mode"] == _COLUMN_SHAPE

    async with AsyncSession(database) as session:
        model = await session.get(KanbanTaskModel, "t1")
        assert model is not None
        # No row was rewritten by hand: the default left the older task asking before it acts.
        assert model.external_permission_mode == "safe"
        assert task_to_domain(model).external_permission_mode == "safe"
        model.external_permission_mode = "allow_all"
        await session.commit()
    async with AsyncSession(database) as session:
        model = await session.get(KanbanTaskModel, "t1")
        assert model is not None
        assert task_to_domain(model).external_permission_mode == "allow_all"
        # A word from no vocabulary the app knows is read as asking, never as permission.
        model.external_permission_mode = "bypass"
        assert task_to_domain(model).external_permission_mode == "safe"


async def test_create_indexes_adds_the_column_a_skipped_migration_left_out(
    database: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _drop_the_column(database)

    # Running the column statement and the one before it in swapped order leaves the ledger holding the other
    # statement's checksum at the column statement's version: the engine only warns and never runs the column statement.
    swapped = list(_FULL_LIST)
    swapped[_ADDED_AT - 1], swapped[_ADDED_AT] = swapped[_ADDED_AT], swapped[_ADDED_AT - 1]
    for statements in (_FULL_LIST[:_ADDED_AT], swapped, _FULL_LIST):
        await _run_migrations(database, monkeypatch, statements)
    assert "external_permission_mode" not in await _task_columns(database)
    async with AsyncSession(database) as session:
        with pytest.raises(OperationalError, match="external_permission_mode"):
            await session.get(KanbanTaskModel, "t1")

    await _create_indexes(database, monkeypatch, _FULL_INDEX_LIST[:_REPEATED_AT])
    assert "external_permission_mode" not in await _task_columns(database)
    await _create_indexes(database, monkeypatch, _FULL_INDEX_LIST)
    assert (await _task_columns(database))["external_permission_mode"] == _COLUMN_SHAPE

    async with AsyncSession(database) as session:
        model = await session.get(KanbanTaskModel, "t1")
        assert model is not None
        assert model.external_permission_mode == "safe"


async def test_create_indexes_leaves_a_database_that_has_the_column_untouched(
    database: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with database.begin() as conn:
        await conn.execute(text("UPDATE kanban_tasks SET external_permission_mode = 'allow_all'"))

    await _create_indexes(database, monkeypatch, _FULL_INDEX_LIST[:_REPEATED_AT])
    await _create_indexes(database, monkeypatch, _FULL_INDEX_LIST)

    assert (await _task_columns(database))["external_permission_mode"] == _COLUMN_SHAPE
    async with AsyncSession(database) as session:
        model = await session.get(KanbanTaskModel, "t1")
        assert model is not None
        assert model.external_permission_mode == "allow_all"


async def test_the_start_after_the_repeat_was_skipped_reports_nothing(
    database: AsyncEngine, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The repeat finds the column already there and is skipped; the ledger keeps its checksum behind a mark.
    await _create_indexes(database, monkeypatch, _FULL_INDEX_LIST[:_REPEATED_AT])
    await _create_indexes(database, monkeypatch, _FULL_INDEX_LIST)

    with caplog.at_level(logging.WARNING, logger="myrm_agent_harness.utils.db.migration_engine"):
        await _create_indexes(database, monkeypatch, _FULL_INDEX_LIST)

    assert "has been modified after being applied" not in caplog.text
