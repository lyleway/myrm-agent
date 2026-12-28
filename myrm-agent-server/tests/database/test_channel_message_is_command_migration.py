"""Existing databases gain ``channel_messages.is_command`` through the append-only migration list, as ``0``."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.database import migrations
from app.database.models import Base


async def _is_command_column(engine: AsyncEngine) -> tuple[str, int, str | None] | None:
    """Declared type, NOT NULL flag and default of ``channel_messages.is_command``; None when the column is absent."""
    async with engine.connect() as conn:
        rows = await conn.execute(text("PRAGMA table_info(channel_messages)"))
        for row in rows:
            if row[1] == "is_command":
                return row[2], row[3], row[4]
    return None


@pytest.mark.asyncio
async def test_run_migrations_adds_is_command_to_existing_channel_messages(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'legacy.db'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            # An upgrading database still carries the message_filter_config table that a later migration alters.
            await conn.execute(text("CREATE TABLE message_filter_config (id INTEGER PRIMARY KEY, pii_mode VARCHAR(50))"))
            await conn.execute(text("ALTER TABLE channel_messages DROP COLUMN is_command"))
            await conn.execute(
                text(
                    "INSERT INTO channel_messages (id, channel, chat_id, sender_id, content, is_trigger, is_group, "
                    "learning_eligible, created_at) VALUES ('legacy', 'feishu', 'chat', 'user', 'hi', 1, 0, 0, "
                    "CURRENT_TIMESTAMP)"
                )
            )
        assert await _is_command_column(engine) is None

        full_list = list(migrations.MIGRATION_STATEMENTS)
        added_at = next(i for i, stmt in enumerate(full_list) if "channel_messages ADD COLUMN is_command" in stmt)
        # An upgrading user already recorded every migration that preceded the is_command statement.
        monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", full_list[:added_at])
        await migrations.run_migrations(engine)
        assert await _is_command_column(engine) is None

        monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", full_list)
        await migrations.run_migrations(engine)

        assert await _is_command_column(engine) == ("BOOLEAN", 1, "0")
        async with engine.connect() as conn:
            legacy_flag = await conn.execute(text("SELECT is_command FROM channel_messages WHERE id = 'legacy'"))
            assert legacy_flag.scalar_one() == 0
    finally:
        await engine.dispose()
