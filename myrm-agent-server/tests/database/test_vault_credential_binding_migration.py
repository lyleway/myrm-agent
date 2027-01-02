"""Saved logins gain their fill bindings through the append-only migration list, unbound; a fresh database skips the ALTERs."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.database import migrations
from app.database.models import Base

_BINDING_COLUMNS = {"origin", "desktop_app_id"}


async def _column_names(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(text("PRAGMA table_info(vault_credentials)"))
        return {str(row[1]) for row in rows}


@pytest.mark.asyncio
async def test_run_migrations_adds_the_bindings_to_saved_logins_as_unbound(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'legacy.db'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            # An upgrading database still carries the message_filter_config table that a later migration alters.
            await conn.execute(text("CREATE TABLE message_filter_config (id INTEGER PRIMARY KEY, pii_mode VARCHAR(50))"))
            await conn.execute(text("ALTER TABLE vault_credentials DROP COLUMN origin"))
            await conn.execute(text("ALTER TABLE vault_credentials DROP COLUMN desktop_app_id"))
            await conn.execute(
                text("INSERT INTO vault_credentials (id, label, encrypted_password) VALUES ('legacy', 'github', 'cipher')")
            )
        assert _BINDING_COLUMNS.isdisjoint(await _column_names(engine))

        full_list = list(migrations.MIGRATION_STATEMENTS)
        added_at = next(i for i, stmt in enumerate(full_list) if "vault_credentials ADD COLUMN origin" in stmt)
        # An upgrading user already recorded every migration that preceded the binding statements.
        monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", full_list[:added_at])
        await migrations.run_migrations(engine)
        assert _BINDING_COLUMNS.isdisjoint(await _column_names(engine))

        monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", full_list)
        await migrations.run_migrations(engine)

        assert _BINDING_COLUMNS <= await _column_names(engine)
        async with engine.connect() as conn:
            legacy = await conn.execute(text("SELECT origin, desktop_app_id FROM vault_credentials WHERE id = 'legacy'"))
            assert tuple(legacy.one()) == (None, None)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_fresh_database_already_has_the_bindings_and_the_alters_are_skipped(tmp_path: Path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'fresh.db'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        await migrations.run_migrations(engine)

        assert _BINDING_COLUMNS <= await _column_names(engine)
    finally:
        await engine.dispose()
