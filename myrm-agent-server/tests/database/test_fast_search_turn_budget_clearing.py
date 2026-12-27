"""The Quick Search preset keeps no turn budget in its row; a row that still holds the one an earlier release seeded is cleared.

The migration touches exactly that row. Every other agent, built-in or custom, keeps the round cap and engine parameters
it has. The statement rides in ``INDEX_STATEMENTS``: a data fix that does nothing to most databases must not raise the
schema version.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.database import migrations
from app.database.migrations import CLEAR_FAST_SEARCH_TURN_BUDGET_SQL, INDEX_STATEMENTS, MIGRATION_STATEMENTS
from app.database.models import Agent
from app.database.models.base import Base

# (engine_params, max_iterations) as an agent row stores them; None is SQL NULL.
_Budget = tuple[dict[str, object] | None, int | None]

_FAST = "builtin-fast-search"
_NO_BUDGET: _Budget = (None, None)
# The shapes the preset row can hold: what an earlier release seeded, and either half of it alone.
_FAST_BUDGETS: dict[str, _Budget] = {
    "both": ({"max_tool_calls": 8}, 30),
    "round-cap-only": (None, 30),
    "call-cap-only": ({"max_tool_calls": 8}, None),
}
# Rows that must come out of the statement as they went in, the ones with the preset's exact numbers included.
_OTHERS: dict[str, _Budget] = {
    "builtin-fast-search-lookalike": ({"max_tool_calls": 8}, 30),
    "builtin-general": ({"max_tool_calls": 40}, 60),
    "custom-researcher": ({"max_tool_calls": 12, "max_bash_calls": 3}, 50),
    "custom-plain": _NO_BUDGET,
}
# Captured once: the upgrade test swaps the list for a prefix of it.
_FULL_INDEX_LIST = list(INDEX_STATEMENTS)
_STATEMENT_AT = _FULL_INDEX_LIST.index(CLEAR_FAST_SEARCH_TURN_BUDGET_SQL)


async def _seed(factory: async_sessionmaker[AsyncSession], budgets: dict[str, _Budget]) -> None:
    async with factory() as db:
        db.add_all(
            Agent(
                id=agent_id,
                name=agent_id,
                description="",
                skill_ids=[],
                mcp_servers=[],
                subagent_ids=[],
                model_config={},
                # Left unset, a column stays SQL NULL; an explicit None would be stored as JSON null.
                **({"engine_params": engine_params} if engine_params is not None else {}),
                max_iterations=max_iterations,
            )
            for agent_id, (engine_params, max_iterations) in budgets.items()
        )
        await db.commit()


@pytest_asyncio.fixture(params=list(_FAST_BUDGETS))
async def session_factory(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine: AsyncEngine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'agents.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[Base.metadata.tables["agents"]]))
    factory = async_sessionmaker(engine, expire_on_commit=False)
    await _seed(factory, {_FAST: _FAST_BUDGETS[request.param], **_OTHERS})
    yield factory
    await engine.dispose()


async def _clear(factory: async_sessionmaker[AsyncSession]) -> int:
    async with factory() as db:
        result = await db.execute(text(CLEAR_FAST_SEARCH_TURN_BUDGET_SQL))
        await db.commit()
        return result.rowcount


async def _budgets(factory: async_sessionmaker[AsyncSession]) -> dict[str, _Budget]:
    async with factory() as db:
        agents = (await db.execute(select(Agent))).scalars().all()
        return {agent.id: (agent.engine_params, agent.max_iterations) for agent in agents}


def test_the_statement_sits_in_the_index_list_and_stays_out_of_the_migration_list() -> None:
    assert INDEX_STATEMENTS.count(CLEAR_FAST_SEARCH_TURN_BUDGET_SQL) == 1
    assert CLEAR_FAST_SEARCH_TURN_BUDGET_SQL not in MIGRATION_STATEMENTS


@pytest.mark.asyncio
async def test_only_the_quick_search_row_loses_its_budget(session_factory: async_sessionmaker[AsyncSession]) -> None:
    assert await _clear(session_factory) == 1

    assert await _budgets(session_factory) == {_FAST: _NO_BUDGET, **_OTHERS}


@pytest.mark.asyncio
async def test_clearing_again_changes_nothing(session_factory: async_sessionmaker[AsyncSession]) -> None:
    await _clear(session_factory)
    cleared = await _budgets(session_factory)

    assert await _clear(session_factory) == 0
    assert await _budgets(session_factory) == cleared


@pytest.mark.asyncio
async def test_the_index_ledger_applies_the_statement_when_a_database_upgrades(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine: AsyncEngine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'upgrade.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    # The first start of a database that already holds the schema records the whole list as applied; the upgrade is the
    # next start, which meets the statement that the first list did not have.
    monkeypatch.setattr(migrations, "INDEX_STATEMENTS", _FULL_INDEX_LIST[:_STATEMENT_AT])
    await migrations.create_indexes(engine)
    await _seed(factory, {_FAST: _FAST_BUDGETS["both"], **_OTHERS})
    monkeypatch.setattr(migrations, "INDEX_STATEMENTS", _FULL_INDEX_LIST)
    await migrations.create_indexes(engine)

    assert await _budgets(factory) == {_FAST: _NO_BUDGET, **_OTHERS}
    await engine.dispose()
