"""The keyed overlay table that shipped without a foreign key gets one, keeping the overlays of chats that still exist."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.database import migrations
from tests.support.real_schema_db import create_real_schema_engine, seed_row

_FULL_LIST = list(migrations.MIGRATION_STATEMENTS)
# The rebuild starts at its first statement: an upgrading database has already recorded everything before it.
_FIRST = next(index for index, sql in enumerate(_FULL_LIST) if "chat_parked_overlays_v2" in sql)
_RELEASED = _FULL_LIST[:_FIRST]
# PRAGMA foreign_key_list rows are (id, seq, table, from, to, on_update, on_delete, match).
_CHAT_FOREIGN_KEY = ("chats", "chat_id", "id", "CASCADE")


async def _chat_foreign_keys(engine: AsyncEngine) -> list[tuple[str, str, str, str]]:
    async with engine.connect() as conn:
        rows = await conn.execute(text("PRAGMA foreign_key_list(chat_parked_overlays)"))
        return [(row[2], row[3], row[4], row[6]) for row in rows]


async def _overlay_chat_ids(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        return {row[0] for row in await conn.execute(text("SELECT chat_id FROM chat_parked_overlays"))}


@pytest.mark.asyncio
async def test_an_upgrading_database_gets_the_chat_foreign_key_and_keeps_the_overlays_of_live_chats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = await create_real_schema_engine(tmp_path / "upgrading.db")
    try:
        async with engine.begin() as conn:
            # The shipped shape: the same columns and no foreign key, so a row can outlive its chat.
            await conn.execute(text("DROP TABLE chat_parked_overlays"))
            await conn.execute(
                text(
                    "CREATE TABLE chat_parked_overlays "
                    "(chat_id VARCHAR(255) NOT NULL PRIMARY KEY, security_overlay JSON NOT NULL)"
                )
            )
            await seed_row(conn, "chats", id="live-chat")
            await conn.execute(
                text(
                    "INSERT INTO chat_parked_overlays (chat_id, security_overlay) VALUES "
                    "('live-chat', '{\"preset\": \"read_only\"}'), ('gone-chat', '{\"preset\": \"explore\"}')"
                )
            )

        monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", _RELEASED)
        await migrations.run_migrations(engine)
        monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", _FULL_LIST)
        await migrations.run_migrations(engine)

        assert await _chat_foreign_keys(engine) == [_CHAT_FOREIGN_KEY]
        assert await _overlay_chat_ids(engine) == {"live-chat"}

        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM chats WHERE id = 'live-chat'"))
        assert await _overlay_chat_ids(engine) == set()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_new_database_gets_the_chat_foreign_key_and_migrations_keep_it(tmp_path: Path) -> None:
    engine = await create_real_schema_engine(tmp_path / "fresh.db")
    try:
        await migrations.run_migrations(engine)
        await migrations.run_migrations(engine)

        assert await _chat_foreign_keys(engine) == [_CHAT_FOREIGN_KEY]
    finally:
        await engine.dispose()
