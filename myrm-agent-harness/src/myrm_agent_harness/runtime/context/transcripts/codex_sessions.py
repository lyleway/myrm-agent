"""The threads Codex keeps, listed and read through its own app server, never by reading its files.

[INPUT]
- toolkits.acp.drivers::resolve_app_server_args (POS: The command line of a known agent: one resolver per transport)
- toolkits.acp.runtime.codex.connection::AppServerConnection, AppServerStartError, server_environment (POS: One running Codex app-server process, started and greeted)
- toolkits.acp.runtime.codex.rpc::JsonRpcPeer, RpcClosedError, RpcError, RpcTimeoutError (POS: A JSON-RPC peer over the stdio of Codex's app server)
- toolkits.acp.runtime.codex.wire::Json, as_int, as_list, as_obj, as_str (POS: Typed reads of the decoded JSON that Codex's app server sends)
- toolkits.acp.runtime.process::ProcessLaunchError (POS: Process ownership of every runtime that starts an agent)
- toolkits.acp.types::RuntimeConfig (POS: ACP runtime type definitions layer.)
- .codex_items::canonical_turns, title_of_thread
- .sessions::DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, SessionPage, SessionSourceError, SessionSourceErrorCode, SessionSummary
- .types::TranscriptParseResult

[OUTPUT]
- CodexSessionSource: a ``SessionSource`` over ``thread/list``, ``thread/read`` and ``thread/turns/list``

[POS]
runtime/context/transcripts/codex_sessions.py
Codex's rollout files are an internal format that changes between its releases; the app server's thread API is the
supported way to read them, so the listing is the server's own (its order, its filters, its cursor). A server is started
for each call and stopped after it: listing is rare, and nothing is kept running for it.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import ClassVar

from myrm_agent_harness.toolkits.acp.drivers import resolve_app_server_args
from myrm_agent_harness.toolkits.acp.runtime.codex.connection import (
    AppServerConnection,
    AppServerStartError,
    server_environment,
)
from myrm_agent_harness.toolkits.acp.runtime.codex.rpc import (
    METHOD_NOT_FOUND,
    JsonRpcPeer,
    Notification,
    RpcClosedError,
    RpcError,
    RpcTimeoutError,
)
from myrm_agent_harness.toolkits.acp.runtime.codex.wire import Json, as_int, as_list, as_obj, as_str
from myrm_agent_harness.toolkits.acp.runtime.process import ProcessLaunchError
from myrm_agent_harness.toolkits.acp.types import RuntimeConfig

from .codex_items import canonical_turns, title_of_thread
from .sessions import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    SessionPage,
    SessionSourceError,
    SessionSourceErrorCode,
    SessionSummary,
)
from .types import TranscriptParseResult

# What the server answers a request whose parameter it does not know (a cursor it did not issue, a thread it has not got).
_INVALID_REQUEST = -32600
_REQUEST_SECONDS = 60.0
# How many turns of a thread are asked for at a time.
_TURN_PAGE = 100


def _cwd_filter(cwd: str) -> str | list[str]:
    """The folder as the server may have recorded it: a thread keeps the path it was started with, a link resolved or not."""
    resolved = os.path.realpath(cwd)
    return cwd if resolved == cwd else [cwd, resolved]


def _summary(thread: Json) -> SessionSummary | None:
    session_id = as_str(thread.get("id"))
    title = title_of_thread(thread, [])
    if not session_id or not title:
        return None
    return SessionSummary(
        session_id=session_id,
        title=title,
        cwd=as_str(thread.get("cwd")) or None,
        created_at=float(as_int(thread.get("createdAt"))),
        updated_at=float(as_int(thread.get("updatedAt"))),
    )


async def _refuse(method: str, params: Mapping[str, object]) -> Mapping[str, object]:
    """Listing and reading never make the server ask anything; whatever it does ask is not answered."""
    raise RpcError(METHOD_NOT_FOUND, f"The host does not answer {method}")


def _ignore(notification: Notification) -> None:
    return None


class CodexSessionSource:
    """The threads of one Codex home (the account's, or Codex's own)."""

    needs_folder: ClassVar[bool] = False

    def __init__(self, name: str, config: RuntimeConfig) -> None:
        if config.command is None:
            msg = "CodexSessionSource requires 'command' in RuntimeConfig"
            raise ValueError(msg)
        self._name = name
        self._config = config
        self._command: str = config.command

    async def list_sessions(
        self, *, cwd: str | None = None, limit: int = DEFAULT_PAGE_SIZE, cursor: str | None = None
    ) -> SessionPage:
        params: dict[str, object] = {
            "limit": max(1, min(limit, MAX_PAGE_SIZE)),
            "sortKey": "updated_at",
            "sortDirection": "desc",
        }
        if cwd:
            params["cwd"] = _cwd_filter(cwd)
        if cursor:
            params["cursor"] = cursor
        async with self._server() as peer:
            response = await self._request(peer, "thread/list", params, refused=SessionSourceErrorCode.INVALID_CURSOR)
        sessions = tuple(
            summary for raw in as_list(response.get("data")) if (summary := _summary(as_obj(raw))) is not None
        )
        return SessionPage(sessions, as_str(response.get("nextCursor")) or None)

    async def read_session(self, session_id: str, *, cwd: str | None = None) -> TranscriptParseResult:
        async with self._server() as peer:
            read = await self._request(
                peer, "thread/read", {"threadId": session_id}, refused=SessionSourceErrorCode.NOT_FOUND
            )
            codex_turns: list[Json] = []
            cursor: str | None = None
            while True:
                params: dict[str, object] = {
                    "threadId": session_id,
                    "limit": _TURN_PAGE,
                    "sortDirection": "asc",
                    "itemsView": "full",
                }
                if cursor is not None:
                    params["cursor"] = cursor
                page = await self._request(peer, "thread/turns/list", params, refused=SessionSourceErrorCode.NOT_FOUND)
                codex_turns.extend(as_obj(raw) for raw in as_list(page.get("data")))
                following = as_str(page.get("nextCursor")) or None
                if following is None or following == cursor:
                    break
                cursor = following
        thread = as_obj(read.get("thread"))
        turns = canonical_turns(codex_turns)
        return TranscriptParseResult(
            session_id=as_str(thread.get("id")) or session_id,
            title=title_of_thread(thread, turns),
            turns=turns,
            source_platform="codex",
            created_at=float(as_int(thread.get("createdAt"))),
            updated_at=float(as_int(thread.get("updatedAt"))),
            detected_workspace_hint=as_str(thread.get("cwd")) or None,
            total_tool_calls=sum(len(turn.tool_calls) for turn in turns),
        )

    @asynccontextmanager
    async def _server(self) -> AsyncIterator[JsonRpcPeer]:
        launch = resolve_app_server_args(self._command, self._config.args, self._config.auth_mode)
        # Nothing here is billed or signed in: the key a config holds stays where it is.
        env, _ = server_environment(self._name, self._config, self._command)
        try:
            connection = await AppServerConnection.open(
                [self._command, *launch.args],
                env=env,
                cwd=tempfile.gettempdir(),
                on_server_request=_refuse,
                observe=_ignore,
                api_key=None,
                client=self._config.client,
            )
        except (AppServerStartError, ProcessLaunchError) as exc:
            raise SessionSourceError(SessionSourceErrorCode.UNAVAILABLE, str(exc)) from exc
        try:
            yield connection.peer
        finally:
            await connection.close(graceful=True)

    @staticmethod
    async def _request(
        peer: JsonRpcPeer, method: str, params: Mapping[str, object], *, refused: SessionSourceErrorCode
    ) -> Json:
        """The server's answer; ``refused`` says what a refusal of the request means to the caller."""
        try:
            return await peer.request(method, params, timeout=_REQUEST_SECONDS)
        except RpcError as exc:
            code = refused if exc.code == _INVALID_REQUEST else SessionSourceErrorCode.UNAVAILABLE
            raise SessionSourceError(code, exc.message) from exc
        except (RpcClosedError, RpcTimeoutError) as exc:
            raise SessionSourceError(
                SessionSourceErrorCode.UNAVAILABLE, "The Codex app server stopped answering"
            ) from exc
