"""A database made before tasks could span several repositories gains the column additively: no row is rewritten and the
migration can run again, whether the database is the live one or a restored older backup."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from app.core.kanban.adapters.sqlalchemy_mapping import task_to_domain
from app.database import migrations
from app.database.models import Base
from app.database.models.kanban import KanbanBoardModel, KanbanTaskModel

# Captured once: the test below swaps ``MIGRATION_STATEMENTS`` for a prefix of it.
_FULL_LIST = list(migrations.MIGRATION_STATEMENTS)
_ADDED_AT = next(i for i, stmt in enumerate(_FULL_LIST) if "kanban_tasks ADD COLUMN extra_repos" in stmt)
_REPOS = ["/work/api", "/work/web"]


async def _task_columns(engine: AsyncEngine) -> dict[str, tuple[str, int]]:
    """Column name to its declared type and its NOT NULL flag."""
    async with engine.connect() as conn:
        rows = await conn.execute(text("PRAGMA table_info(kanban_tasks)"))
        return {row[1]: (row[2], row[3]) for row in rows}


@pytest.mark.asyncio
async def test_run_migrations_adds_a_nullable_extra_repos_column_to_existing_kanban_tasks(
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
            session.add(
                KanbanTaskModel(
                    id="t1",
                    board_id="b1",
                    title="Made before tasks could span repositories",
                    status="backlog",
                    workspace_path="/work/api",
                    branch="main",
                )
            )
            await session.commit()
        async with engine.begin() as conn:
            await conn.execute(text("ALTER TABLE kanban_tasks DROP COLUMN extra_repos"))
        assert "extra_repos" not in await _task_columns(engine)

        # An upgrading user already recorded every migration that preceded this one.
        monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", _FULL_LIST[:_ADDED_AT])
        await migrations.run_migrations(engine)
        assert "extra_repos" not in await _task_columns(engine)

        monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", _FULL_LIST)
        await migrations.run_migrations(engine)
        assert (await _task_columns(engine))["extra_repos"] == ("JSON", 0)

        # The migration is not run twice, and running it again changes nothing.
        await migrations.run_migrations(engine)
        assert (await _task_columns(engine))["extra_repos"] == ("JSON", 0)

        async with AsyncSession(engine) as session:
            model = await session.get(KanbanTaskModel, "t1")
            assert model is not None
            # No row was rewritten: the task keeps its one repository and spans no further one.
            assert (model.workspace_path, model.branch, model.extra_repos_json) == ("/work/api", "main", None)
            assert task_to_domain(model).extra_repos == []
            model.extra_repos_json = _REPOS
            await session.commit()
        async with AsyncSession(engine) as session:
            model = await session.get(KanbanTaskModel, "t1")
            assert model is not None
            assert task_to_domain(model).extra_repos == _REPOS
    finally:
        await engine.dispose()
