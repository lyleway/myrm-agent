"""What the tests of the saved-session import have in common: a source of saved sessions that is not a CLI, and the turns it holds.

[INPUT]
- myrm_agent_harness.api (POS: the canonical turns and the contract of a source of saved sessions)
- app.services.external_agents.session_import::ImportableAgent (POS: an agent with a source of saved sessions)
- app.database.models::UserConfig, app.services.config.encryption::ConfigEncryptionService (POS: the sealed config rows the real loaders read)

[OUTPUT]
- FakeSource / FolderFakeSource: a source that lists and reads what it was given, and records what it was asked
- turn / call / parse_result / summary: the pieces a source holds
- agent_of: an importable agent over a source
- unique: a name no other test uses (the database is shared by the tests of a run)
- create_chat / create_task: the chats (optionally forks of another) and kanban tasks that hold a conversation, stored for real (tasks go on the ``board_id`` fixture)
- configure_agents / detect_on_this_machine / write_claude_session: the user's agents, the CLIs found on this machine (none unless given), and a session file written the way Claude Code writes it
- user_configs_in_database: the real config loaders over a database that holds exactly the entries given, so no model provider exists unless one is given

[POS]
Shared by ``tests/services/external_agents/session_import`` and ``tests/api/external_agents``. The fake keeps the contract of
the harness source (a keyset cursor, ``needs_folder``, the errors) so a test exercises the server's half against it.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar, cast

import pytest
from myrm_agent_harness.api import (
    CanonicalToolCall,
    CanonicalTranscriptTurn,
    CanonicalTurnRole,
    SessionPage,
    SessionSourceError,
    SessionSourceErrorCode,
    SessionSummary,
    TranscriptParseResult,
)
from myrm_agent_harness.runtime.context.transcripts.claude_sessions import project_folder
from myrm_agent_harness.toolkits.acp.types import delegation_session_id
from myrm_agent_harness.toolkits.kanban.types import KanbanTask
from sqlalchemy import Table, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.channel_bridge.config_cache import invalidate_user_configs_cache
from app.core.kanban.adapters.sqlalchemy_store import SqlAlchemyKanbanStore
from app.database.models import UserConfig
from app.database.models.chat import Chat, ConversationFork
from app.database.models.kanban import KanbanTaskModel
from app.platform_utils import get_session_factory
from app.services.config.encryption import ConfigEncryptionService
from app.services.external_agents.session_import import ImportableAgent
from app.services.external_agents.session_import import agents as agents_module


def unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def turn(
    role: CanonicalTurnRole,
    content: str,
    *,
    calls: Sequence[CanonicalToolCall] = (),
    at: float = 0.0,
    thinking: str | None = None,
) -> CanonicalTranscriptTurn:
    return CanonicalTranscriptTurn(
        turn_id=unique("turn"), role=role, content=content, thinking_trace=thinking, tool_calls=list(calls), timestamp=at
    )


def call(name: str, arguments: Mapping[str, object] | None = None, *, exit_code: int = 0) -> CanonicalToolCall:
    return CanonicalToolCall(call_id=unique("call"), tool_name=name, arguments=dict(arguments or {}), exit_code=exit_code)


def parse_result(
    session_id: str,
    turns: Sequence[CanonicalTranscriptTurn],
    *,
    cwd: str | None = None,
    title: str = "",
    created_at: float = 0.0,
    updated_at: float = 0.0,
) -> TranscriptParseResult:
    return TranscriptParseResult(
        session_id=session_id,
        title=title,
        turns=list(turns),
        source_platform="claude_code",
        created_at=created_at,
        updated_at=updated_at,
        detected_workspace_hint=cwd,
    )


def summary(session_id: str, *, title: str = "", cwd: str | None = None, updated_at: float = 0.0) -> SessionSummary:
    return SessionSummary(session_id=session_id, title=title, cwd=cwd, created_at=0.0, updated_at=updated_at)


class FakeSource:
    """Lists ``summaries`` ``limit`` at a time (the cursor is the index of the next one) and reads ``results`` by id."""

    needs_folder: ClassVar[bool] = False

    def __init__(
        self,
        summaries: Sequence[SessionSummary] = (),
        results: Mapping[str, TranscriptParseResult] | None = None,
        *,
        failure: SessionSourceError | None = None,
    ) -> None:
        self._summaries = list(summaries)
        self._results = dict(results or {})
        self._failure = failure
        self.listed: list[tuple[str | None, int, str | None]] = []
        self.read: list[tuple[str, str | None]] = []

    async def list_sessions(self, *, cwd: str | None = None, limit: int = 50, cursor: str | None = None) -> SessionPage:
        self.listed.append((cwd, limit, cursor))
        if self._failure is not None:
            raise self._failure
        start = int(cursor) if cursor is not None else 0
        matching = [s for s in self._summaries if cwd is None or s.cwd == cwd]
        page = matching[start : start + limit]
        return SessionPage(tuple(page), str(start + limit) if start + limit < len(matching) else None)

    async def read_session(self, session_id: str, *, cwd: str | None = None) -> TranscriptParseResult:
        self.read.append((session_id, cwd))
        if self._failure is not None:
            raise self._failure
        if session_id not in self._results:
            raise SessionSourceError(SessionSourceErrorCode.NOT_FOUND, f"No session {session_id}")
        return self._results[session_id]


class FolderFakeSource(FakeSource):
    """An agent that answers for one folder at a time."""

    needs_folder: ClassVar[bool] = True


def agent_of(source: FakeSource, *, name: str = "claude", backend: str = "claude") -> ImportableAgent:
    return ImportableAgent(name, backend, source)


async def create_chat(
    *,
    chat_id: str | None = None,
    agent: str | None = None,
    cli_session_id: str | None = None,
    trashed: bool = False,
    updated_at: datetime | None = None,
    raw_sessions: dict[str, object] | None = None,
    fork_of: str | None = None,
) -> str:
    """A stored chat; with ``agent`` and ``cli_session_id`` it continues that conversation, ``raw_sessions`` is the column as is.

    ``fork_of`` makes it a fork of that chat (which holds none of the parent's sessions, as a real fork).
    """
    chat_id = chat_id or unique("chat")
    sessions = raw_sessions
    if agent is not None and cli_session_id is not None:
        sessions = {delegation_session_id(agent, chat_id): {"cli_session_id": cli_session_id, "cwd": "/work"}}
    async with get_session_factory()() as db:
        db.add(
            Chat(
                id=chat_id,
                title="held",
                external_cli_sessions=sessions,
                deleted_at=datetime.now(UTC) if trashed else None,
                updated_at=updated_at or datetime.now(UTC),
            )
        )
        await db.flush()
        if fork_of is not None:
            db.add(ConversationFork(child_chat_id=chat_id, parent_chat_id=fork_of))
        await db.commit()
    return chat_id


async def create_task(board: str, *, agent: str, cli_session_id: str) -> str:
    """A stored kanban task that continues the conversation ``cli_session_id`` of ``agent``."""
    task = await SqlAlchemyKanbanStore().save_task(
        KanbanTask(task_id=unique("task"), board_id=board, title="Fix it", external_agent=agent)
    )
    async with get_session_factory()() as db:
        await db.execute(
            update(KanbanTaskModel)
            .where(KanbanTaskModel.id == task.task_id)
            .values(
                external_cli_sessions={
                    delegation_session_id(agent, task.task_id): {"cli_session_id": cli_session_id, "cwd": "/work"}
                }
            )
        )
        await db.commit()
    return task.task_id


def detect_on_this_machine(monkeypatch: pytest.MonkeyPatch, found: Sequence[dict[str, object]] = ()) -> None:
    """Make ``found`` the CLIs this machine has, which a user who set up no agents is given; by default there are none."""

    async def resolve(configured: list[dict[str, object]] | None) -> list[dict[str, object]]:
        return configured or list(found)

    monkeypatch.setattr(agents_module, "resolve_external_agent_backends", resolve)


def configure_agents(monkeypatch: pytest.MonkeyPatch, entries: Sequence[dict[str, object]]) -> None:
    """Make ``entries`` the external agents of the user: explicit settings, so nothing is detected on this machine."""

    async def load_user_config_entry(config_key: str) -> dict[str, object]:
        assert config_key == "externalAgents"
        return {"agents": list(entries)}

    monkeypatch.setattr(agents_module, "load_user_config_entry", load_user_config_entry)
    detect_on_this_machine(monkeypatch)


@asynccontextmanager
async def user_configs_in_database(
    monkeypatch: pytest.MonkeyPatch, configs: Mapping[str, dict[str, object]], *, key_lost: bool = False
) -> AsyncIterator[None]:
    """The real config loaders over a database that holds exactly ``configs``, each entry sealed the way it is at rest.

    Nothing else is stored, so no model provider exists unless ``configs`` holds one. With ``key_lost`` the loaders open
    the entries with a key other than the one that sealed them.
    """
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(cast(Table, UserConfig.__table__).create)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    sealing = ConfigEncryptionService(encryption_key=os.urandom(32), is_sandbox=False, is_local=True)
    opening = ConfigEncryptionService(encryption_key=os.urandom(32), is_sandbox=False, is_local=True) if key_lost else sealing
    async with sessions() as session:
        for key, value in configs.items():
            stored, sealed = sealing.encrypt_if_needed(key, value)
            session.add(
                UserConfig(
                    id=unique("config"),
                    config_key=key,
                    config_value={"_cipher": stored} if sealed else value,
                    is_encrypted=sealed,
                    version="1_0",
                    last_device_id="test",
                    updated_at=datetime.now(UTC),
                )
            )
        await session.commit()

    @asynccontextmanager
    async def get_session() -> AsyncIterator[AsyncSession]:
        async with sessions() as session:
            yield session

    monkeypatch.setattr("app.database.connection.get_session", get_session)
    monkeypatch.setattr("app.services.config.encryption.get_encryption_service", lambda: opening)
    # The batch loader caches what it read for 30 s; a result read from another database must not answer for this one.
    invalidate_user_configs_cache()
    try:
        yield
    finally:
        invalidate_user_configs_cache()
        await engine.dispose()


def write_claude_session(home: Path, session_id: str, *, cwd: str, prompt: str, answer: str = "ok") -> Path:
    """A session of Claude Code under ``home``: a prompt and its answer, in ``projects/<folder>/<session>.jsonl``."""
    directory = home / "projects" / project_folder(cwd)
    directory.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, object]] = [
        {
            "type": "user",
            "uuid": f"{session_id}-u",
            "parentUuid": None,
            "cwd": cwd,
            "timestamp": "2026-10-26T07:48:36.024Z",
            "message": {"role": "user", "content": prompt},
        },
        {
            "type": "assistant",
            "uuid": f"{session_id}-a",
            "parentUuid": f"{session_id}-u",
            "cwd": cwd,
            "timestamp": "2026-10-26T07:48:40.000Z",
            "message": {"role": "assistant", "content": [{"type": "text", "text": answer}]},
        },
    ]
    path = directory / f"{session_id}.jsonl"
    path.write_text("\n".join(json.dumps(entry) for entry in entries) + "\n", encoding="utf-8")
    return path
