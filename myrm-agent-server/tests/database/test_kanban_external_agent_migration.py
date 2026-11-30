"""Existing databases must gain the external-agent columns of ``kanban_tasks`` through the append-only migration list."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from app.database import migrations
from app.database.models import Base
from app.database.models.kanban import KanbanBoardModel, KanbanTaskModel

# Captured once: the test below swaps ``MIGRATION_STATEMENTS`` for a prefix of it.
_FULL_LIST = list(migrations.MIGRATION_STATEMENTS)
_ADDED_AT = next(i for i, stmt in enumerate(_FULL_LIST) if "kanban_tasks ADD COLUMN external_agent" in stmt)
_NEW_COLUMNS = ("external_agent", "external_cli_sessions")
_SESSIONS = {"claude:t1": {"cli_session_id": "cli-7", "cwd": "/work"}}


async def _task_columns(engine: AsyncEngine) -> dict[str, tuple[str, int]]:
    """Column name to its declared type and its NOT NULL flag."""
    async with engine.connect() as conn:
        rows = await conn.execute(text("PRAGMA table_info(kanban_tasks)"))
        return {row[1]: (row[2], row[3]) for row in rows}


@pytest.mark.asyncio
async def test_run_migrations_adds_nullable_external_agent_columns_to_existing_kanban_tasks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'legacy.db'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            # An upgrading database still carries the message_filter_config table that a later migration alters.
            await conn.execute(text("CREATE TABLE message_filter_config (id INTEGER PRIMARY KEY, pii_mode VARCHAR(50))"))
        async with AsyncSession(engine) as session:
            session.add(KanbanBoardModel(id="b1", name="Board"))
            await session.flush()
            session.add(KanbanTaskModel(id="t1", board_id="b1", title="Made before the columns existed", status="backlog"))
            await session.commit()
        async with engine.begin() as conn:
            for column in _NEW_COLUMNS:
                await conn.execute(text(f"ALTER TABLE kanban_tasks DROP COLUMN {column}"))
        assert not set(_NEW_COLUMNS) & set(await _task_columns(engine))

        # An upgrading user already recorded every migration that preceded these two.
        monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", _FULL_LIST[:_ADDED_AT])
        await migrations.run_migrations(engine)
        assert not set(_NEW_COLUMNS) & set(await _task_columns(engine))

        monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", _FULL_LIST)
        await migrations.run_migrations(engine)

        columns = await _task_columns(engine)
        assert (columns["external_agent"], columns["external_cli_sessions"]) == (("VARCHAR(255)", 0), ("JSON", 0))

        # A task made before the columns existed ran on the built-in worker, which is what no external agent means.
        async with AsyncSession(engine) as session:
            task = await session.get(KanbanTaskModel, "t1")
            assert task is not None
            assert (task.external_agent, task.external_cli_sessions) == (None, None)
            task.external_agent = "claude"
            task.external_cli_sessions = _SESSIONS
            await session.commit()
        async with AsyncSession(engine) as session:
            task = await session.get(KanbanTaskModel, "t1")
            assert task is not None
            assert (task.external_agent, task.external_cli_sessions) == ("claude", _SESSIONS)
    finally:
        await engine.dispose()
