"""The sessions of an ACP agent: which one a harness session is on, and how a conversation is given back to it.

[INPUT]
- toolkits.acp.runtime.acp.ask_mode::SessionReport (POS: The mode an ACP agent reports a session to be in: the one fact ``safe`` holds the agent to)
- toolkits.acp.runtime.acp.capabilities::AgentCapabilities (POS: What an ACP agent said it can do in ``initialize``)
- toolkits.acp.runtime.session_book::CliSessionBook (POS: Session continuity state of the runtimes that continue an agent's own conversation)
- toolkits.acp.mcp_servers::HttpMcpServer, McpServerConfig, StdioMcpServer (POS: The MCP servers a host hands a delegated agent)
- toolkits.acp.types::CliSessionRecord, CliSessionStore (POS: ACP runtime type definitions layer. Provides all ACP-related core abstractions and data structures, serving as the foundation for the entire ACP module.)
- toolkits.acp.status_updates::ContinuityStatus (POS: ACP status_update vocabulary: the notices a turn reports to its host, and the factories that build them)
- acp (POS: ACP SDK; optional extra, imported when a session is opened)

[OUTPUT]
- AgentSessions: ``open`` the ACP session of a harness session, and which sessions the running agent holds
- OpenedSession: the session a turn runs in, what the agent reports of it when it has just opened it, why it is not the conversation recorded earlier, which MCP servers it runs without, which extra folders it runs with, whether the agent just created it, and the startup text its adapter reported for it
- AcpMcpServers, acp_mcp_servers: the MCP servers of a turn as an ACP session takes them, and the ones the agent cannot take
- AUTH_REQUIRED_CODE: the JSON-RPC code of an agent that wants a login first

[POS]
The continuity half of AcpRuntime. A conversation is a session of the agent; its id is recorded per harness session
(and written through to the host's ``CliSessionStore`` when there is one), so a new agent process, or a new host
process, gets the conversation back from the agent's own storage: ``session/resume`` when the agent advertised it,
else ``session/load`` (the history it replays reaches the handler before the turn begins and is dropped there),
else a fresh session that says so. An agent that advertised
neither has nothing to give back, and nothing is recorded for it. The MCP servers of a session are the ones of the turn
that opened it and stay with it: a later turn that names another set changes nothing in a session the agent process
holds (a new process that gets the conversation back takes the set of its turn, and a host that varies its servers
builds a new pool); an HTTP server the agent did not advertise it takes is left out and reported on every turn of that
session. The extra folders of a session are handed over the same way (``additionalDirectories``, only to an agent
that advertised it) but a turn that names another set reopens the session with it, since ACP has no request that
changes the folders of a live one and a folder the host stopped naming must stop being reachable; an agent that
cannot reopen a session starts a new one, with a notice. A record that names another account is not given back, and
neither is one that names none when the agent's sessions are shared by every account: the session starts new with
``session_expired``.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.acp.mcp_servers import HttpMcpServer, McpServerConfig, StdioMcpServer
from myrm_agent_harness.toolkits.acp.runtime.acp.ask_mode import SessionReport
from myrm_agent_harness.toolkits.acp.runtime.acp.capabilities import AgentCapabilities
from myrm_agent_harness.toolkits.acp.runtime.session_book import CliSessionBook
from myrm_agent_harness.toolkits.acp.status_updates import ContinuityStatus
from myrm_agent_harness.toolkits.acp.types import CliSessionRecord, CliSessionStore

if TYPE_CHECKING:
    from acp import ClientSideConnection
    from acp.schema import HttpMcpServer as AcpHttpMcpServer
    from acp.schema import McpServerStdio

    type AcpMcpServer = McpServerStdio | AcpHttpMcpServer

logger = logging.getLogger(__name__)

# JSON-RPC error code of ACP's ``auth_required``: how Gemini and Qwen answer a session request without a login.
AUTH_REQUIRED_CODE = -32000


@dataclass(frozen=True, slots=True)
class OpenedSession:
    """The ACP session a turn runs in."""

    agent_session_id: str
    # What the agent reports of a session it has just opened or given back; None for one the running agent already held.
    reported: SessionReport | None = None
    # Why the conversation recorded earlier did not continue in this session.
    notice: ContinuityStatus | None = None
    # The names of the MCP servers the agent runs this session without.
    mcp_left_out: tuple[str, ...] = ()
    # The extra folders the session runs with: all of the turn's, or none when the agent takes none.
    roots: tuple[str, ...] = ()
    # A session the agent just created: it holds no conversation yet, so it is the one to give earlier messages.
    fresh: bool = False
    # The startup text the adapter reports for a session it created (in the response's ``_meta``); None otherwise.
    startup_info: str | None = None


@dataclass(frozen=True, slots=True)
class AcpMcpServers:
    """The MCP servers of a turn as an ACP session takes them."""

    # None when there is nothing to hand over: the SDK's default stays.
    servers: list[AcpMcpServer] | None
    # An HTTP server goes only to an agent that advertised ``mcpCapabilities.http``; the others are named here.
    left_out: tuple[str, ...] = ()


def acp_mcp_servers(mcp_servers: Sequence[McpServerConfig] | None, agent: AgentCapabilities) -> AcpMcpServers:
    """The MCP servers a turn brings, as the servers an ACP session is opened with."""
    from acp.schema import EnvVariable, HttpHeader, McpServerStdio
    from acp.schema import HttpMcpServer as AcpHttpMcpServer

    servers: list[AcpMcpServer] = []
    left_out: list[str] = []
    for server in mcp_servers or ():
        match server:
            case StdioMcpServer():
                servers.append(
                    McpServerStdio(
                        name=server.name,
                        command=server.command,
                        args=list(server.args),
                        env=[EnvVariable(name=key, value=value) for key, value in sorted((server.env or {}).items())],
                    )
                )
            case HttpMcpServer() if agent.mcp_http:
                headers = [HttpHeader(name=key, value=value) for key, value in sorted(server.headers.items())]
                servers.append(AcpHttpMcpServer(name=server.name, url=server.url, headers=headers))
            case HttpMcpServer():
                left_out.append(server.name)
    return AcpMcpServers(servers or None, tuple(left_out))


@dataclass(frozen=True, slots=True)
class _Held:
    """A session the running agent holds, and what it was opened with."""

    agent_session_id: str
    # The MCP servers it runs without.
    mcp_left_out: tuple[str, ...]
    # The extra folders it was opened with.
    roots: frozenset[str]


def _canonical_account(account: str) -> str:
    """The account home as records keep it: absolute, with its symbolic links resolved, so one home has one spelling."""
    if not account.strip() or not os.path.isabs(account):
        msg = f"An account home must be an absolute path, not {account!r}"
        raise ValueError(msg)
    return os.path.realpath(account)


def _startup_info(created: object) -> str | None:
    """The startup text a new session's response carries under ``_meta.piAcp`` (pi-acp's own key), or None.

    Read from the response's metadata, not from the messages that follow, so the text that will be dropped is known
    before the turn reads a single message.
    """
    meta = getattr(created, "field_meta", None)
    pi_acp = meta.get("piAcp") if isinstance(meta, dict) else None
    text = pi_acp.get("startupInfo") if isinstance(pi_acp, dict) else None
    return text if isinstance(text, str) and text else None


class AgentSessions:
    """The sessions of one runtime: the ones the running agent holds, and the record each conversation keeps."""

    def __init__(
        self,
        owner: str,
        workspace: str,
        session_store: CliSessionStore | None,
        *,
        account: str | None = None,
        bridge_state: bool = False,
    ) -> None:
        self._owner = owner
        self._workspace = workspace
        # The account the agent runs as. None for an agent whose home is not relocated: its records name no account.
        self._account = None if account is None else _canonical_account(account)
        # An agent whose sessions every account shares: a record that names no account is not trusted to be this one's.
        self._bridge_state = bridge_state
        self._records = CliSessionBook(owner, session_store)
        # Harness session id -> the session of the running agent; an agent process holds only its own.
        self._held: dict[str, _Held] = {}

    def __contains__(self, session_id: object) -> bool:
        return session_id in self._held

    def agent_session(self, session_id: str) -> str | None:
        """The ACP session id the running agent holds for ``session_id``."""
        held = self._held.get(session_id)
        return held.agent_session_id if held else None

    def held(self) -> list[str]:
        """The ACP session ids the running agent holds."""
        return [held.agent_session_id for held in self._held.values()]

    def agent_lost(self) -> None:
        """The agent process is gone and the sessions it held with it; the record of each conversation stays."""
        self._held.clear()

    def clear_memory(self) -> None:
        """The runtime is closed: nothing is kept in memory (a store still holds its records)."""
        self.agent_lost()
        self._records.clear_memory()

    def _continues(self, record: CliSessionRecord) -> bool:
        """Whether the agent may give back ``record``'s conversation under this runtime's account.

        A record that names its account continues only under that account. One that names none continues unless the
        agent's sessions are shared by every account, which cannot tell whose conversation it is.
        """
        if record.account is not None:
            return record.account == self._account
        return not self._bridge_state

    async def open(
        self,
        conn: ClientSideConnection,
        session_id: str,
        agent: AgentCapabilities,
        mcp_servers: Sequence[McpServerConfig] | None,
        roots: Sequence[str] = (),
    ) -> OpenedSession:
        """The ACP session of ``session_id``: the one the agent holds, the recorded one given back, or a fresh one.

        ``roots`` are the extra folders of the turn: the session runs with exactly those (an agent that did not
        advertise ``additionalDirectories`` runs without them, and the result names none). A held session
        keeps the folders it was opened with, so another set opens the session again; what is held changes only
        once that has worked, and a refused attempt leaves the held session as it was.

        Raises:
            acp.RequestError: the agent refused to open any session (a refused login among them).
        """
        given = tuple(roots) if agent.additional_directories else ()
        held = self._held.get(session_id)
        superseded = False
        if held is not None:
            if held.roots == frozenset(given):
                return OpenedSession(held.agent_session_id, mcp_left_out=held.mcp_left_out, roots=given)
            superseded = True
        mcp = acp_mcp_servers(mcp_servers, agent)
        servers = mcp.servers
        notice: ContinuityStatus | None = None
        record = await self._records.recorded(session_id)
        if record is not None and not self._continues(record):
            logger.info(
                "acp_session_account_mismatch name=%s session=%s recorded_account=%s account=%s",
                self._owner,
                session_id,
                record.account,
                self._account,
            )
            notice, record = ContinuityStatus.SESSION_EXPIRED, None
        elif record is not None and record.cwd != self._workspace:
            logger.info(
                "acp_session_cwd_changed name=%s session=%s recorded_cwd=%s cwd=%s",
                self._owner,
                session_id,
                record.cwd,
                self._workspace,
            )
            notice, record = ContinuityStatus.WORKSPACE_CHANGED, None
        if record is not None:
            reopened = await self._reopen(conn, record.cli_session_id, agent, servers, given)
            if reopened is not None:
                self._held[session_id] = _Held(record.cli_session_id, mcp.left_out, frozenset(given))
                return replace(reopened, mcp_left_out=mcp.left_out, roots=given)
            notice = ContinuityStatus.SESSION_EXPIRED
        elif superseded and notice is None:
            # An agent that can give no conversation back (nothing was recorded) cannot carry it into new folders.
            notice = ContinuityStatus.SESSION_EXPIRED
        created = await conn.new_session(
            cwd=self._workspace, additional_directories=list(given) or None, mcp_servers=servers
        )
        self._held[session_id] = _Held(created.session_id, mcp.left_out, frozenset(given))
        if agent.resume_session or agent.load_session:
            self._records.remember(session_id, CliSessionRecord(created.session_id, self._workspace, self._account))
            await self._records.persist(session_id)
        logger.info("acp_session_created name=%s session=%s", self._owner, session_id)
        report = SessionReport(created.modes, created.config_options)
        return OpenedSession(
            created.session_id, report, notice, mcp.left_out, given, fresh=True, startup_info=_startup_info(created)
        )

    async def _reopen(
        self,
        conn: ClientSideConnection,
        agent_session_id: str,
        agent: AgentCapabilities,
        servers: list[AcpMcpServer] | None,
        roots: tuple[str, ...],
    ) -> OpenedSession | None:
        """The agent's own continuation of ``agent_session_id``, or None when it cannot continue it."""
        from acp import RequestError

        try:
            folders = list(roots) or None
            if agent.resume_session:
                response = await conn.resume_session(
                    session_id=agent_session_id,
                    cwd=self._workspace,
                    additional_directories=folders,
                    mcp_servers=servers,
                )
                how = "resumed"
            elif agent.load_session:
                response = await conn.load_session(
                    session_id=agent_session_id,
                    cwd=self._workspace,
                    additional_directories=folders,
                    mcp_servers=servers,
                )
                how = "loaded"
            else:
                logger.warning("acp_session_not_continuable name=%s reason=no_capability", self._owner)
                return None
        except RequestError as exc:
            if exc.code == AUTH_REQUIRED_CODE:
                raise
            # The agent no longer knows the conversation (removed, or kept by another version).
            logger.warning("acp_session_stale name=%s code=%s error=%s", self._owner, exc.code, exc)
            return None
        logger.info("acp_session_%s name=%s", how, self._owner)
        return OpenedSession(agent_session_id, SessionReport(response.modes, response.config_options))
