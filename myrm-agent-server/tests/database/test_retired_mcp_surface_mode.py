"""The migration removes the ``mcp_surface_mode`` key from saved agents and rollback snapshots.

It touches only rows that hold the key, keeps every other parameter, leaves rows that are not valid JSON alone, and
does not rewrite the read-only edit history. The statements ride in ``INDEX_STATEMENTS``: a data fix that does nothing
to most databases must not raise the schema version.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.database import migrations
from app.database.migrations import (
    INDEX_STATEMENTS,
    MIGRATION_STATEMENTS,
    STRIP_RETIRED_MCP_SURFACE_MODE_FROM_SNAPSHOTS_SQL,
    STRIP_RETIRED_MCP_SURFACE_MODE_SQL,
)
from app.database.models import Agent
from app.database.models.agent import AgentProfileSnapshot
from app.database.models.agent_history import AgentProfileHistory
from app.database.models.base import Base

_HISTORY_DATA = {"engine_params": {"mcp_surface_mode": "direct_fc"}}

# agent id -> ``engine_params`` as stored (None is SQL NULL), including forms no valid save writes.
_AGENT_PARAMS: dict[str, str | None] = {
    "only-mode": json.dumps({"mcp_surface_mode": "auto"}),
    "mode-with-others": json.dumps({"timeout_seconds": 120, "mcp_surface_mode": "direct_fc", "moa_overlay": {"mode": "x"}}),
    "obsolete-value": json.dumps({"mcp_surface_mode": "catalog_invoke", "keep": 1}),
    "mode-null-value": '{"mcp_surface_mode": null, "keep": 1}',
    "no-mode": json.dumps({"timeout_seconds": 60}),
    "empty-object": "{}",
    "json-null": "null",
    "sql-null": None,
    "array-root": "[1, 2]",
    "malformed": "{not json",
}
# The rows the statement rewrites; None is SQL NULL, the form a save writes for an agent with no parameters.
_AGENT_CHANGED: dict[str, object] = {
    "only-mode": None,
    "mode-with-others": {"timeout_seconds": 120, "moa_overlay": {"mode": "x"}},
    "obsolete-value": {"keep": 1},
    "mode-null-value": {"keep": 1},
}

_SNAPSHOT_DATA: dict[str, str] = {
    "snap-with-others": json.dumps({"display_name": "A", "engine_params": {"timeout_seconds": 90, "mcp_surface_mode": "auto"}}),
    "snap-only-mode": json.dumps({"engine_params": {"mcp_surface_mode": "direct_fc"}}),
    "snap-null-params": json.dumps({"engine_params": None}),
    "snap-no-params": json.dumps({"display_name": "B"}),
    "snap-malformed": "{not json",
}
_SNAPSHOT_CHANGED: dict[str, object] = {
    "snap-with-others": {"display_name": "A", "engine_params": {"timeout_seconds": 90}},
    "snap-only-mode": {"engine_params": {}},
}

_HOLDER_ID = "snapshot-holder"
# Captured once: the upgrade test swaps the list for a prefix of it.
_FULL_INDEX_LIST = list(INDEX_STATEMENTS)
# Statements appended later sit after the two, so nothing here may count from the end of the list.
_STATEMENTS_AT = _FULL_INDEX_LIST.index(STRIP_RETIRED_MCP_SURFACE_MODE_SQL)


def _agent(agent_id: str) -> Agent:
    return Agent(
        id=agent_id,
        name=agent_id,
        description="",
        skill_ids=[],
        mcp_servers=[],
        subagent_ids=[],
        model_config={},
    )


async def _seed(factory: async_sessionmaker[AsyncSession]) -> None:
    async with factory() as db:
        db.add_all(_agent(agent_id) for agent_id in (*_AGENT_PARAMS, _HOLDER_ID))
        await db.flush()
        db.add_all(AgentProfileSnapshot(id=snapshot_id, agent_id=_HOLDER_ID, snapshot_data={}) for snapshot_id in _SNAPSHOT_DATA)
        db.add(AgentProfileHistory(id="history-1", agent_id=_HOLDER_ID, version=1, name="v1", snapshot_data=_HISTORY_DATA))
        await db.flush()
        # Raw writes store the exact text, including values the ORM would never produce.
        for agent_id, raw in _AGENT_PARAMS.items():
            await db.execute(text("UPDATE agents SET engine_params = :raw WHERE id = :id"), {"raw": raw, "id": agent_id})
        for snapshot_id, raw in _SNAPSHOT_DATA.items():
            await db.execute(
                text("UPDATE agent_profile_snapshots SET snapshot_data = :raw WHERE id = :id"),
                {"raw": raw, "id": snapshot_id},
            )
        await db.commit()


@pytest_asyncio.fixture
async def session_factory(tmp_path: Path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine: AsyncEngine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'agents.db'}")
    tables = [Base.metadata.tables[name] for name in ("agents", "agent_profile_snapshots", "agent_profile_history")]
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
    factory = async_sessionmaker(engine, expire_on_commit=False)
    await _seed(factory)
    yield factory
    await engine.dispose()


async def _run(factory: async_sessionmaker[AsyncSession], statement: str) -> int:
    async with factory() as db:
        result = await db.execute(text(statement))
        await db.commit()
        return result.rowcount


async def _stored(factory: async_sessionmaker[AsyncSession], sql: str) -> dict[str, str | None]:
    async with factory() as db:
        return {row[0]: row[1] for row in (await db.execute(text(sql))).all()}


async def _agent_params(factory: async_sessionmaker[AsyncSession]) -> dict[str, str | None]:
    return await _stored(factory, "SELECT id, engine_params FROM agents")


async def _snapshots(factory: async_sessionmaker[AsyncSession]) -> dict[str, str | None]:
    return await _stored(factory, "SELECT id, snapshot_data FROM agent_profile_snapshots")


def _loaded(stored: str | None) -> object:
    assert stored is not None
    return json.loads(stored)


def test_both_statements_sit_side_by_side_in_the_index_list_and_stay_out_of_the_migration_list() -> None:
    assert INDEX_STATEMENTS[_STATEMENTS_AT : _STATEMENTS_AT + 2] == [
        STRIP_RETIRED_MCP_SURFACE_MODE_SQL,
        STRIP_RETIRED_MCP_SURFACE_MODE_FROM_SNAPSHOTS_SQL,
    ]
    assert INDEX_STATEMENTS.count(STRIP_RETIRED_MCP_SURFACE_MODE_SQL) == 1
    assert INDEX_STATEMENTS.count(STRIP_RETIRED_MCP_SURFACE_MODE_FROM_SNAPSHOTS_SQL) == 1
    assert STRIP_RETIRED_MCP_SURFACE_MODE_SQL not in MIGRATION_STATEMENTS
    assert STRIP_RETIRED_MCP_SURFACE_MODE_FROM_SNAPSHOTS_SQL not in MIGRATION_STATEMENTS


@pytest.mark.asyncio
async def test_agents_lose_only_the_retired_key(session_factory: async_sessionmaker[AsyncSession]) -> None:
    changed = await _run(session_factory, STRIP_RETIRED_MCP_SURFACE_MODE_SQL)

    after = await _agent_params(session_factory)
    assert changed == len(_AGENT_CHANGED)
    for agent_id, raw in _AGENT_PARAMS.items():
        if agent_id not in _AGENT_CHANGED:
            assert after[agent_id] == raw, agent_id
        elif _AGENT_CHANGED[agent_id] is None:
            assert after[agent_id] is None, agent_id
        else:
            assert _loaded(after[agent_id]) == _AGENT_CHANGED[agent_id], agent_id


@pytest.mark.asyncio
async def test_snapshots_lose_only_the_retired_key(session_factory: async_sessionmaker[AsyncSession]) -> None:
    changed = await _run(session_factory, STRIP_RETIRED_MCP_SURFACE_MODE_FROM_SNAPSHOTS_SQL)

    after = await _snapshots(session_factory)
    assert changed == len(_SNAPSHOT_CHANGED)
    for snapshot_id, raw in _SNAPSHOT_DATA.items():
        if snapshot_id not in _SNAPSHOT_CHANGED:
            assert after[snapshot_id] == raw, snapshot_id
        else:
            assert _loaded(after[snapshot_id]) == _SNAPSHOT_CHANGED[snapshot_id], snapshot_id


@pytest.mark.asyncio
async def test_the_edit_history_keeps_what_each_version_held(session_factory: async_sessionmaker[AsyncSession]) -> None:
    await _run(session_factory, STRIP_RETIRED_MCP_SURFACE_MODE_SQL)
    await _run(session_factory, STRIP_RETIRED_MCP_SURFACE_MODE_FROM_SNAPSHOTS_SQL)

    history = await _stored(session_factory, "SELECT id, snapshot_data FROM agent_profile_history")
    assert _loaded(history["history-1"]) == _HISTORY_DATA


@pytest.mark.asyncio
@pytest.mark.parametrize("statement", [STRIP_RETIRED_MCP_SURFACE_MODE_SQL, STRIP_RETIRED_MCP_SURFACE_MODE_FROM_SNAPSHOTS_SQL])
async def test_running_a_statement_again_changes_nothing(
    session_factory: async_sessionmaker[AsyncSession], statement: str
) -> None:
    await _run(session_factory, statement)
    agents, snapshots = await _agent_params(session_factory), await _snapshots(session_factory)

    assert await _run(session_factory, statement) == 0
    assert (await _agent_params(session_factory), await _snapshots(session_factory)) == (agents, snapshots)


@pytest.mark.asyncio
async def test_the_index_ledger_applies_both_statements_when_a_database_upgrades(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine: AsyncEngine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'upgrade.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    # The first start of a database that already holds the schema records the whole list as applied; the upgrade is the
    # next start, which meets the two statements that the first list did not have.
    monkeypatch.setattr(migrations, "INDEX_STATEMENTS", _FULL_INDEX_LIST[:_STATEMENTS_AT])
    await migrations.create_indexes(engine)
    await _seed(factory)
    monkeypatch.setattr(migrations, "INDEX_STATEMENTS", _FULL_INDEX_LIST)
    await migrations.create_indexes(engine)

    agents, snapshots = await _agent_params(factory), await _snapshots(factory)
    assert _loaded(agents["mode-with-others"]) == _AGENT_CHANGED["mode-with-others"]
    assert _loaded(snapshots["snap-with-others"]) == _SNAPSHOT_CHANGED["snap-with-others"]
    await engine.dispose()
