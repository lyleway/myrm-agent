"""The conversations an ACP agent keeps, listed with ``session/list`` and replayed with ``session/load``.

[INPUT]
- toolkits.acp.drivers::resolve_acp_args (POS: The command line of a known agent: one resolver per transport)
- toolkits.acp.runtime._base::build_safe_env (POS: Base class for RuntimeBackend implementations)
- toolkits.acp.runtime.acp.callback::client_capabilities (POS: ACP callback handler for the AcpRuntime backend)
- toolkits.acp.runtime.acp.capabilities::AgentCapabilities (POS: What an ACP agent said it can do in ``initialize``)
- toolkits.acp.runtime.acp.sessions::AUTH_REQUIRED_CODE (POS: The continuity half of AcpRuntime)
- toolkits.acp.runtime.acp.startup::missing_program_refusal (POS: What must hold before an ACP agent takes a turn)
- toolkits.acp.runtime.acp.stalled_agent::leave_transport (POS: Bounded stop of an ACP agent that has stopped reading its stdin)
- toolkits.acp.types::RuntimeConfig (POS: ACP runtime type definitions layer.)
- .acp_history::canonical_turns
- .sessions::DEFAULT_PAGE_SIZE, SessionPage, SessionSourceError, SessionSourceErrorCode, SessionSummary, title_of
- .types::TranscriptParseResult

[OUTPUT]
- AcpSessionSource: a ``SessionSource`` over an agent that advertised ``sessionCapabilities.list`` and ``loadSession``

[POS]
runtime/context/transcripts/acp_sessions.py
An agent is asked only for what it advertised in ``initialize``: one that did not advertise listing or replay has no
conversations a host may take, and the agent's own files are never scanned. The page of a list is the agent's own (the protocol has no page size).
A session is read by loading it: the agent replays the conversation to the client before it answers, and the replay is
the transcript. The folder of a conversation is named in the request, never entered: the agent starts in a neutral
folder, and whatever the agent asks of the client (an approval, a file, a terminal) is left unanswered, so reading a
conversation grants nothing. It is stopped after each call.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
from collections.abc import AsyncIterator, Awaitable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, ClassVar

from myrm_agent_harness.toolkits.acp.drivers import resolve_acp_args
from myrm_agent_harness.toolkits.acp.runtime._base import build_safe_env
from myrm_agent_harness.toolkits.acp.runtime.acp.callback import client_capabilities
from myrm_agent_harness.toolkits.acp.runtime.acp.capabilities import AgentCapabilities
from myrm_agent_harness.toolkits.acp.runtime.acp.sessions import AUTH_REQUIRED_CODE
from myrm_agent_harness.toolkits.acp.runtime.acp.stalled_agent import leave_transport
from myrm_agent_harness.toolkits.acp.runtime.acp.startup import missing_program_refusal
from myrm_agent_harness.toolkits.acp.types import RuntimeConfig

from .acp_history import canonical_turns
from .sessions import (
    DEFAULT_PAGE_SIZE,
    SessionPage,
    SessionSourceError,
    SessionSourceErrorCode,
    SessionSummary,
    title_of,
)
from .types import CanonicalTurnRole, TranscriptParseResult

if TYPE_CHECKING:
    from acp import ClientSideConnection

_CALL_SECONDS = 90.0


class _Replay:
    """The client side of a load: keeps the history the agent replays and answers nothing else."""

    def __init__(self) -> None:
        self.updates: list[Mapping[str, object]] = []

    def on_connect(self, conn: object) -> None:
        return None

    async def session_update(self, session_id: str, update: object, **kwargs: object) -> None:
        dump = getattr(update, "model_dump", None)
        if callable(dump):
            self.updates.append(dump(mode="json", by_alias=True, exclude_none=True))

    async def ext_notification(self, method: str, params: dict[str, object]) -> None:
        return None


@dataclass(frozen=True, slots=True)
class _Started:
    conn: ClientSideConnection
    agent: AgentCapabilities
    replay: _Replay


def _epoch(moment: str | None) -> float:
    """An ISO 8601 moment as epoch seconds; 0.0 when the agent did not say or said it in a way this cannot read."""
    if not moment:
        return 0.0
    try:
        return datetime.fromisoformat(moment).timestamp()
    except ValueError:
        return 0.0


class AcpSessionSource:
    """The conversations of one ACP agent."""

    # ``session/load`` takes the folder a conversation ran in, and Qwen lists only the folder it is asked about.
    needs_folder: ClassVar[bool] = True

    def __init__(self, name: str, config: RuntimeConfig) -> None:
        if config.command is None:
            msg = "AcpSessionSource requires 'command' in RuntimeConfig"
            raise ValueError(msg)
        self._name = name
        self._config = config
        self._command: str = config.command

    async def list_sessions(
        self, *, cwd: str | None = None, limit: int = DEFAULT_PAGE_SIZE, cursor: str | None = None
    ) -> SessionPage:
        """A page of the agent's list; ``limit`` is not the protocol's to ask, the agent sizes its pages."""
        async with self._agent() as started:
            self._require_importable(started.agent)
            response = await self._call(
                started.conn.list_sessions(cwd=cwd, cursor=cursor), refused=SessionSourceErrorCode.UNAVAILABLE
            )
        return SessionPage(
            tuple(
                SessionSummary(
                    session_id=info.session_id,
                    title=title_of(info.title or ""),
                    cwd=info.cwd,
                    created_at=0.0,
                    updated_at=_epoch(info.updated_at),
                )
                for info in response.sessions
            ),
            response.next_cursor or None,
        )

    async def read_session(self, session_id: str, *, cwd: str | None = None) -> TranscriptParseResult:
        if not cwd:
            raise SessionSourceError(
                SessionSourceErrorCode.NOT_FOUND, f"{self._name} finds a conversation by the folder it ran in"
            )
        async with self._agent() as started:
            self._require_importable(started.agent)
            await self._call(
                started.conn.load_session(cwd=cwd, session_id=session_id, mcp_servers=[]),
                refused=SessionSourceErrorCode.NOT_FOUND,
            )
            updates = list(started.replay.updates)
        turns = canonical_turns(updates)
        stamps = [turn.timestamp for turn in turns if turn.timestamp > 0]
        first = next((turn.content for turn in turns if turn.role is CanonicalTurnRole.USER), "")
        return TranscriptParseResult(
            session_id=session_id,
            title=title_of(first),
            turns=turns,
            source_platform="acp",
            created_at=min(stamps, default=0.0),
            updated_at=max(stamps, default=0.0),
            detected_workspace_hint=cwd,
            total_tool_calls=sum(len(turn.tool_calls) for turn in turns),
        )

    def _require_importable(self, agent: AgentCapabilities) -> None:
        """An agent has conversations a host may take only if it lists them and replays them: a replay of a conversation
        nobody can pick is not a thing to offer, and a list of conversations that cannot be replayed is no better."""
        if not agent.list_sessions:
            raise SessionSourceError(
                SessionSourceErrorCode.UNSUPPORTED, f"{self._name} does not list the conversations it keeps"
            )
        if not agent.load_session:
            raise SessionSourceError(
                SessionSourceErrorCode.UNSUPPORTED, f"{self._name} does not replay the conversations it keeps"
            )

    @asynccontextmanager
    async def _agent(self) -> AsyncIterator[_Started]:
        try:
            from acp import PROTOCOL_VERSION, spawn_agent_process
            from acp.schema import Implementation
        except ModuleNotFoundError as exc:
            msg = "The ACP SDK is not installed; install it with: pip install 'myrm-agent-harness[acp]'"
            raise SessionSourceError(SessionSourceErrorCode.UNAVAILABLE, msg) from exc
        replay = _Replay()
        launch = resolve_acp_args(self._command, self._config.args)
        transport = spawn_agent_process(
            # The SDK's client interface is wider than a replay needs; the callbacks it never makes are not defined.
            replay,  # type: ignore[arg-type]
            launch.executable,
            *launch.args,
            env=build_safe_env(self._config),
            cwd=tempfile.gettempdir(),
        )
        try:
            conn, process = await transport.__aenter__()
        except FileNotFoundError as exc:
            if not os.path.isdir(tempfile.gettempdir()):
                raise
            refusal = missing_program_refusal(self._command, (launch.executable, *launch.args), self._name)
            raise SessionSourceError(SessionSourceErrorCode.UNAVAILABLE, refusal.error.message) from exc
        except OSError as exc:
            raise SessionSourceError(
                SessionSourceErrorCode.UNAVAILABLE, f"{self._name} could not be started: {exc}"
            ) from exc
        try:
            client = self._config.client
            init = await self._call(
                conn.initialize(
                    protocol_version=PROTOCOL_VERSION,
                    client_capabilities=client_capabilities(),
                    client_info=Implementation(name=client.name, title=client.title, version=client.version),
                ),
                refused=SessionSourceErrorCode.UNAVAILABLE,
            )
            yield _Started(conn, AgentCapabilities.of(init), replay)
        finally:
            await leave_transport(transport, process, self._name)

    async def _call[Answer](self, request: Awaitable[Answer], *, refused: SessionSourceErrorCode) -> Answer:
        """The agent's answer to ``request``; ``refused`` says what its refusal means to the caller (a login it asks for never is not found)."""
        from acp import RequestError

        try:
            async with asyncio.timeout(_CALL_SECONDS):
                return await request
        except RequestError as exc:
            code = SessionSourceErrorCode.UNAVAILABLE if exc.code == AUTH_REQUIRED_CODE else refused
            raise SessionSourceError(code, str(exc)) from exc
        except TimeoutError as exc:
            raise SessionSourceError(SessionSourceErrorCode.UNAVAILABLE, f"{self._name} stopped answering") from exc
