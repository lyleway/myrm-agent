"""Existing databases must gain the nullable ``busy_input_mode`` column of ``agents`` through the append-only migration list."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.database import migrations
from app.database.models import Base

# Captured once: the test below swaps ``MIGRATION_STATEMENTS`` for prefixes of it.
_FULL_LIST = list(migrations.MIGRATION_STATEMENTS)
_ADDING_STATEMENT = "ALTER TABLE agents ADD COLUMN busy_input_mode VARCHAR(16)"


def _agent_columns(engine: Engine) -> dict[str, tuple[str, int]]:
    """Column name to its declared type and its NOT NULL flag."""
    with engine.connect() as conn:
        return {row[1]: (row[2], row[3]) for row in conn.execute(text("PRAGMA table_info(agents)"))}


@pytest.mark.asyncio
async def test_run_migrations_adds_a_nullable_busy_input_mode_to_existing_agents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _FULL_LIST.count(_ADDING_STATEMENT) == 1, "exactly one migration statement must add agents.busy_input_mode"
    added_at = _FULL_LIST.index(_ADDING_STATEMENT)
    db_file = tmp_path / "legacy.db"
    legacy = create_engine(f"sqlite:///{db_file}")
    try:
        Base.metadata.create_all(legacy)
        with legacy.begin() as conn:
            # An upgrading database still carries the message_filter_config table that a later migration alters.
            conn.execute(text("CREATE TABLE message_filter_config (id INTEGER PRIMARY KEY, pii_mode VARCHAR(50))"))
            conn.execute(text("ALTER TABLE agents DROP COLUMN busy_input_mode"))
        assert "busy_input_mode" not in _agent_columns(legacy)

        upgrading = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
        try:
            # An upgrading user already recorded every migration that preceded this one.
            monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", _FULL_LIST[:added_at])
            await migrations.run_migrations(upgrading)
            assert "busy_input_mode" not in _agent_columns(legacy)

            monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", _FULL_LIST[: added_at + 1])
            await migrations.run_migrations(upgrading)
        finally:
            await upgrading.dispose()

        # Nullable: an agent made before the column existed keeps the composer default, which is what no stored mode means.
        assert _agent_columns(legacy)["busy_input_mode"] == ("VARCHAR(16)", 0)
    finally:
        legacy.dispose()
