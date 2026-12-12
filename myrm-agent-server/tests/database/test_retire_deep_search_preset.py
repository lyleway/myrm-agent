"""The Deep Search preset is retired: its row goes, chats bound to it move to the general agent, nothing else changes.

The cascade onto the preset's history, snapshots and secrets and the reset of a project's default agent are the foreign
keys' work, so every engine here carries the application's own connect hook (foreign keys on). ``chats.agent_id`` comes
in two shapes: a database the ORM built has a plain column, one that grew the column through the released statement has
a foreign key to ``agents`` with ``ON DELETE SET NULL``. Both are covered, and so is the upgrade through the real index
list.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.database import migrations
from app.database.factory import set_sqlite_pragma
from app.database.models import Agent, AgentProfileHistory, AgentProfileSnapshot, AgentSecret, Base, Chat, Project

_RETIRED = "builtin-deep-search"
_GENERAL = "builtin-general"
_FAST = "builtin-fast-search"
_CUSTOM = "custom-agent"
_STAMP = "2026-01-02 03:04:05"
_OWNED_TABLES = ("agent_profile_history", "agent_profile_snapshots", "agent_secrets")
_AGENT_TABLES = [
    Base.metadata.tables[model.__tablename__]
    for model in (Agent, AgentProfileHistory, AgentProfileSnapshot, AgentSecret, Project)
]
_CHAT_AGENT_COLUMN = next(
    sql for sql in migrations.MIGRATION_STATEMENTS if sql.startswith("ALTER TABLE chats ADD COLUMN agent_id")
)
_CHAT_AGENTS = {
    "chat-retired-1": _RETIRED,
    "chat-retired-2": _RETIRED,
    "chat-fast": _FAST,
    "chat-custom": _CUSTOM,
    "chat-unbound": None,
}

_FULL_INDEXES = list(migrations.INDEX_STATEMENTS)
# An upgrading database already recorded every index statement that precedes the retirement.
_RELEASED_INDEXES = _FULL_INDEXES[: _FULL_INDEXES.index(migrations.REBIND_RETIRED_DEEP_SEARCH_CHATS_SQL)]

_Rows = list[tuple[object, ...]]
_State = dict[str, _Rows]


@dataclass(frozen=True)
class _ChatsDb:
    engine: AsyncEngine
    foreign_key: bool


def _expected_after(*, retired_chats_end_up: str | None = _GENERAL, general_present: bool = True) -> _State:
    """The state after the retirement of the rows ``_seed_agents`` and ``_seed_chats`` write."""
    agents = [_FAST, _CUSTOM, *([_GENERAL] if general_present else [])]
    state: _State = {
        "agents": sorted((agent_id,) for agent_id in agents),
        "chats": [
            ("chat-custom", _CUSTOM),
            ("chat-fast", _FAST),
            ("chat-retired-1", retired_chats_end_up),
            ("chat-retired-2", retired_chats_end_up),
            ("chat-unbound", None),
        ],
        "projects": [("project-custom", _CUSTOM), ("project-none", None), ("project-retired", None)],
    }
    for table in _OWNED_TABLES:
        state[table] = [(f"{table}-{_CUSTOM}", _CUSTOM)]
    return state


@pytest_asyncio.fixture
async def engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'app.db'}")
    event.listen(engine.sync_engine, "connect", set_sqlite_pragma)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(params=[False, True], ids=["orm_built_chats", "chats_with_released_foreign_key"])
async def chats_db(request: pytest.FixtureRequest, engine: AsyncEngine) -> _ChatsDb:
    """A database whose ``chats`` table has the shape one of the two origins leaves."""
    foreign_key: bool = request.param
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=_AGENT_TABLES))
        await conn.execute(text("CREATE TABLE chats (id VARCHAR(255) PRIMARY KEY, updated_at VARCHAR(32))"))
        await conn.execute(text(_CHAT_AGENT_COLUMN if foreign_key else "ALTER TABLE chats ADD COLUMN agent_id VARCHAR(255)"))
        listed = await conn.execute(text('SELECT "table", "from", on_delete FROM pragma_foreign_key_list(\'chats\')'))
        assert [tuple(row) for row in listed] == ([("agents", "agent_id", "SET NULL")] if foreign_key else [])
    return _ChatsDb(engine, foreign_key)


async def _seed_agents(engine: AsyncEngine, *, general_present: bool = True) -> None:
    agent_ids = [_RETIRED, _FAST, _CUSTOM, *([_GENERAL] if general_present else [])]
    async with async_sessionmaker(engine, expire_on_commit=False).begin() as session:
        session.add_all(Agent(id=agent_id, name=agent_id, description="") for agent_id in agent_ids)
        await session.flush()
        for agent_id in (_RETIRED, _CUSTOM):
            session.add(AgentProfileHistory(id=f"{_OWNED_TABLES[0]}-{agent_id}", agent_id=agent_id, version=1, name=agent_id))
            session.add(AgentProfileSnapshot(id=f"{_OWNED_TABLES[1]}-{agent_id}", agent_id=agent_id, snapshot_data={}))
            session.add(AgentSecret(id=f"{_OWNED_TABLES[2]}-{agent_id}", agent_id=agent_id, secret_key="key", secret_value="v"))
        session.add_all(
            [
                Project(id="project-retired", name="Retired", default_agent_id=_RETIRED),
                Project(id="project-custom", name="Custom", default_agent_id=_CUSTOM),
                Project(id="project-none", name="None"),
            ]
        )


async def _seed_chats(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        for chat_id, agent_id in _CHAT_AGENTS.items():
            await conn.execute(
                text("INSERT INTO chats (id, agent_id, updated_at) VALUES (:id, :agent_id, :stamp)"),
                {"id": chat_id, "agent_id": agent_id, "stamp": _STAMP},
            )


async def _state(engine: AsyncEngine) -> _State:
    queries = {
        "agents": "SELECT id FROM agents ORDER BY id",
        "chats": "SELECT id, agent_id FROM chats ORDER BY id",
        "projects": "SELECT id, default_agent_id FROM projects ORDER BY id",
        **{table: f"SELECT id, agent_id FROM {table} ORDER BY id" for table in _OWNED_TABLES},
    }
    async with engine.connect() as conn:
        return {name: [tuple(row) for row in await conn.execute(text(sql))] for name, sql in queries.items()}


async def _chat_update_times(engine: AsyncEngine) -> _Rows:
    async with engine.connect() as conn:
        return [tuple(row) for row in await conn.execute(text("SELECT id, updated_at FROM chats ORDER BY id"))]


async def _retire(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.execute(text(migrations.REBIND_RETIRED_DEEP_SEARCH_CHATS_SQL))
        await conn.execute(text(migrations.DELETE_RETIRED_DEEP_SEARCH_PRESET_SQL))


async def _boot(engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, indexes: list[str]) -> None:
    monkeypatch.setattr(migrations, "INDEX_STATEMENTS", indexes)
    await migrations.run_migrations(engine)
    await migrations.create_indexes(engine)


def test_the_two_statements_sit_together_in_the_index_list_and_not_in_the_migration_list() -> None:
    # A new MIGRATION_STATEMENTS entry would raise the schema version and an older build would then refuse the database.
    rebind, delete = migrations.REBIND_RETIRED_DEEP_SEARCH_CHATS_SQL, migrations.DELETE_RETIRED_DEEP_SEARCH_PRESET_SQL
    assert rebind not in migrations.MIGRATION_STATEMENTS
    assert delete not in migrations.MIGRATION_STATEMENTS
    # The rebind runs first: once the row is gone, a foreign key would clear the chats' agent instead of moving them.
    assert _FULL_INDEXES.index(rebind) + 1 == _FULL_INDEXES.index(delete)


@pytest.mark.asyncio
async def test_the_row_goes_its_chats_move_and_every_other_row_stays(chats_db: _ChatsDb) -> None:
    await _seed_agents(chats_db.engine)
    await _seed_chats(chats_db.engine)
    update_times = await _chat_update_times(chats_db.engine)

    await _retire(chats_db.engine)

    assert await _state(chats_db.engine) == _expected_after()
    # Rebinding is not activity: the sidebar order, which follows the update time, does not move.
    assert await _chat_update_times(chats_db.engine) == update_times


@pytest.mark.asyncio
async def test_a_second_run_changes_nothing(chats_db: _ChatsDb) -> None:
    await _seed_agents(chats_db.engine)
    await _seed_chats(chats_db.engine)

    await _retire(chats_db.engine)
    await _retire(chats_db.engine)

    assert await _state(chats_db.engine) == _expected_after()


@pytest.mark.asyncio
async def test_without_a_general_row_the_run_does_not_fail_and_the_preset_still_goes(chats_db: _ChatsDb) -> None:
    # Rebinding to a row that is not there would break the foreign key of a database that carries one and abort the start.
    await _seed_agents(chats_db.engine, general_present=False)
    await _seed_chats(chats_db.engine)

    await _retire(chats_db.engine)

    # The foreign key clears the chats' agent when the row goes; the plain column of an ORM-built database keeps the id.
    assert await _state(chats_db.engine) == _expected_after(
        retired_chats_end_up=None if chats_db.foreign_key else _RETIRED, general_present=False
    )


@pytest.mark.asyncio
async def test_an_upgrading_database_is_retired_through_the_real_index_list(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await _boot(engine, monkeypatch, _RELEASED_INDEXES)
    await _seed_agents(engine)
    async with async_sessionmaker(engine, expire_on_commit=False).begin() as session:
        session.add_all(Chat(id=chat_id, agent_id=agent_id) for chat_id, agent_id in _CHAT_AGENTS.items())
    assert (_RETIRED,) in (await _state(engine))["agents"]
    update_times = await _chat_update_times(engine)

    await _boot(engine, monkeypatch, _FULL_INDEXES)

    assert await _state(engine) == _expected_after()
    assert await _chat_update_times(engine) == update_times

    # A later start finds both statements recorded and does nothing.
    await _boot(engine, monkeypatch, _FULL_INDEXES)
    assert await _state(engine) == _expected_after()
