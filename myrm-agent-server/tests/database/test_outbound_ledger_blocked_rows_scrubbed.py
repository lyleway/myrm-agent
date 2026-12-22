"""An upgrading database loses the text that blocked outbound messages left in the ledger before it stopped keeping it."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.database import migrations
from app.database.models import Base

_FULL_LIST = list(migrations.MIGRATION_STATEMENTS)
_SCRUB = "UPDATE outbound_action_ledger SET content_summary = NULL, content_hash = NULL WHERE outcome = 'blocked'"
_SUMMARY = "call me on 13812345678"
_HASH = "a" * 64


@pytest.fixture
async def upgrading_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncEngine]:
    """A database that recorded every migration before the scrub."""
    assert _FULL_LIST.count(_SCRUB) == 1, "exactly one migration statement must scrub the blocked ledger rows"
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'upgrading.db'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", _FULL_LIST[: _FULL_LIST.index(_SCRUB)])
        await migrations.run_migrations(engine)
        yield engine
    finally:
        await engine.dispose()


async def _summaries_and_hashes(engine: AsyncEngine) -> dict[str, tuple[str | None, str | None]]:
    async with engine.connect() as conn:
        rows = await conn.execute(text("SELECT id, content_summary, content_hash FROM outbound_action_ledger"))
        return {row[0]: (row[1], row[2]) for row in rows}


@pytest.mark.asyncio
async def test_blocked_rows_lose_their_text_and_the_rows_of_sent_messages_keep_theirs(
    upgrading_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with upgrading_engine.begin() as conn:
        for row_id, outcome in (("blocked-1", "blocked"), ("delivered-1", "delivered"), ("failed-1", "failed")):
            await conn.execute(
                text(
                    "INSERT INTO outbound_action_ledger (id, channel, target, content_hash, content_summary, outcome, "
                    "created_at) VALUES (:id, 'slack', '#general', :hash, :summary, :outcome, CURRENT_TIMESTAMP)"
                ),
                {"id": row_id, "hash": _HASH, "summary": _SUMMARY, "outcome": outcome},
            )

    monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", _FULL_LIST)
    await migrations.run_migrations(upgrading_engine)
    await migrations.run_migrations(upgrading_engine)

    assert await _summaries_and_hashes(upgrading_engine) == {
        "blocked-1": (None, None),
        "delivered-1": (_SUMMARY, _HASH),
        "failed-1": (_SUMMARY, _HASH),
    }
