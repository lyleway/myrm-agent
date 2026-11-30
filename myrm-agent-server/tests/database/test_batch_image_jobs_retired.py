"""Existing databases lose the batch image job table and ``media_library.batch_job_id``; fresh ones never keep them."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.database import migrations
from app.database.models import Base, MediaLibrary

_TABLE = "batch_image_jobs"
_COLUMN = "batch_job_id"
# A database built from the migration list indexes the link column as ``idx_…``; one built from the ORM while the model
# still mapped the column with ``index=True`` indexes it as ``ix_…``.
_MIGRATED_INDEX = "idx_media_library_batch_job_id"
_ORM_INDEX = "ix_media_library_batch_job_id"
_CREATE_MIGRATED_INDEX = f"CREATE INDEX IF NOT EXISTS {_MIGRATED_INDEX} ON media_library({_COLUMN})"
_CREATE_ORM_INDEX = f"CREATE INDEX {_ORM_INDEX} ON media_library ({_COLUMN})"
_DROP_MIGRATED_INDEX = f"DROP INDEX IF EXISTS {_MIGRATED_INDEX}"
_DROP_ORM_INDEX = f"DROP INDEX IF EXISTS {_ORM_INDEX}"
_DROP_COLUMN = f"ALTER TABLE media_library DROP COLUMN {_COLUMN}"
_DROP_TABLE = f"DROP TABLE IF EXISTS {_TABLE}"
_FULL_LIST = list(migrations.INDEX_STATEMENTS)
# A migrated database already recorded every statement that precedes the first drop.
_RELEASED = _FULL_LIST[: _FULL_LIST.index(_DROP_MIGRATED_INDEX)]
# A database built from the ORM ran the first drops as well, up to the pair that removes the ORM's index.
_RELEASED_WITH_FIRST_DROPS = _FULL_LIST[: _FULL_LIST.index(_DROP_ORM_INDEX)]

_ADD_COLUMN = f"ALTER TABLE media_library ADD COLUMN {_COLUMN} VARCHAR(32)"
# The table the models no longer map.
_CREATE_TABLE = """CREATE TABLE batch_image_jobs (
        id VARCHAR(32) PRIMARY KEY,
        status VARCHAR(20) NOT NULL DEFAULT 'draft',
        plan JSON,
        concurrency INTEGER NOT NULL DEFAULT 3,
        total_items INTEGER NOT NULL DEFAULT 0,
        completed_items INTEGER NOT NULL DEFAULT 0,
        failed_items INTEGER NOT NULL DEFAULT 0,
        estimated_cost VARCHAR(32),
        session_id VARCHAR(255),
        error_message TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        started_at TIMESTAMP,
        finished_at TIMESTAMP
    )"""
# The two shapes of a database that still holds the retired structures: the table, and the link column with its index.
_MIGRATED_DB_DDL = (_ADD_COLUMN, _CREATE_MIGRATED_INDEX, _CREATE_TABLE)
_ORM_BUILT_DB_DDL = (_ADD_COLUMN, _CREATE_ORM_INDEX, _CREATE_TABLE)


async def _tables(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        return {row[0] for row in await conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))}


async def _indexes(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        return {row[0] for row in await conn.execute(text("SELECT name FROM sqlite_master WHERE type='index'"))}


async def _media_columns(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        return {row[1] for row in await conn.execute(text("PRAGMA table_info(media_library)"))}


async def _create_database(engine: AsyncEngine, ddl: tuple[str, ...]) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        for statement in ddl:
            await conn.execute(text(statement))


async def _apply(engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, statements: list[str]) -> None:
    monkeypatch.setattr(migrations, "INDEX_STATEMENTS", statements)
    await migrations.create_indexes(engine)


async def _seed_media_linked_to_a_job(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO media_library (id, media_type, source, content_type, file_size, storage_key, "
                "prompt, model, session_id, batch_job_id) VALUES ('media_kept', 'image', 'generate', 'image/png', "
                "3, 'media/sandbox/media_kept.png', 'a lighthouse', 'gpt-image-2.6-sunburst', 'chat-1', 'job-1')"
            )
        )
        await conn.execute(text("INSERT INTO batch_image_jobs (id, status) VALUES ('job-1', 'completed')"))


async def _assert_the_retired_structures_are_gone(engine: AsyncEngine) -> None:
    assert _TABLE not in await _tables(engine)
    assert _COLUMN not in await _media_columns(engine)
    assert not {_MIGRATED_INDEX, _ORM_INDEX} & await _indexes(engine)


async def _assert_the_media_survived(engine: AsyncEngine) -> None:
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as session:
        media = (await session.execute(select(MediaLibrary))).scalar_one()
    assert (media.id, media.prompt, media.model, media.session_id, media.storage_key) == (
        "media_kept",
        "a lighthouse",
        "gpt-image-2.6-sunburst",
        "chat-1",
        "media/sandbox/media_kept.png",
    )


def test_the_index_goes_before_the_column_it_covers() -> None:
    # SQLite refuses to drop an indexed column, and both statements share one list and one ledger.
    first_column_drop = _FULL_LIST.index(_DROP_COLUMN)
    last_column_drop = len(_FULL_LIST) - 1 - _FULL_LIST[::-1].index(_DROP_COLUMN)
    assert _FULL_LIST.index(_CREATE_MIGRATED_INDEX) < _FULL_LIST.index(_DROP_MIGRATED_INDEX) < first_column_drop
    assert _FULL_LIST.index(_DROP_TABLE) > _FULL_LIST.index(_DROP_MIGRATED_INDEX)
    assert _FULL_LIST.index(_DROP_ORM_INDEX) + 1 == last_column_drop > first_column_drop


def test_the_models_map_neither_the_table_nor_the_column() -> None:
    assert _TABLE not in Base.metadata.tables
    assert _COLUMN not in MediaLibrary.__table__.columns


@pytest.mark.asyncio
async def test_a_migrated_database_loses_the_table_and_the_column_and_keeps_its_media(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'migrated.db'}")
    try:
        await _create_database(engine, _MIGRATED_DB_DDL)
        await _apply(engine, monkeypatch, _RELEASED)
        assert _COLUMN in await _media_columns(engine)
        assert _MIGRATED_INDEX in await _indexes(engine)
        await _seed_media_linked_to_a_job(engine)

        await _apply(engine, monkeypatch, _FULL_LIST)

        await _assert_the_retired_structures_are_gone(engine)
        await _assert_the_media_survived(engine)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_database_built_from_the_orm_loses_its_own_index_and_the_column_and_keeps_its_media(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'orm_built.db'}")
    try:
        await _create_database(engine, _ORM_BUILT_DB_DDL)
        await _apply(engine, monkeypatch, _RELEASED)
        await _seed_media_linked_to_a_job(engine)

        # The first drops do not name the ORM's index: the table goes, the indexed column stays.
        await _apply(engine, monkeypatch, _RELEASED_WITH_FIRST_DROPS)
        assert _TABLE not in await _tables(engine)
        assert _COLUMN in await _media_columns(engine)
        assert _ORM_INDEX in await _indexes(engine)

        await _apply(engine, monkeypatch, _FULL_LIST)

        await _assert_the_retired_structures_are_gone(engine)
        await _assert_the_media_survived(engine)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_database_that_never_had_them_skips_the_drops(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'never_had_them.db'}")
    try:
        await _create_database(engine, ())
        await _apply(engine, monkeypatch, _RELEASED)

        await _apply(engine, monkeypatch, _FULL_LIST)

        await _assert_the_retired_structures_are_gone(engine)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_new_database_never_keeps_them_and_migrations_stay_idempotent(tmp_path: Path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'fresh.db'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        await migrations.create_indexes(engine)
        await migrations.create_indexes(engine)

        await _assert_the_retired_structures_are_gone(engine)
    finally:
        await engine.dispose()
