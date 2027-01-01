"""Persistent, self-healing MCP session actor — one warm session per server.

[INPUT]
- mcp::ClientSession (POS: MCP SDK high-level session client)
- tool_converter::convert_mcp_tools (POS: MCP→LangChain tool converter)
- tool_listing::list_all_mcp_tools (POS: the whole tools/list catalogue of one server, all pages)
- auth_state::MCPAuthState (POS: whether the server refuses our credentials, fed by the transport's responses)
- credential_owner::credential_owner_of (POS: whose credentials an auth provider presents to its server)
- session_loss::SessionLossWatch (POS: whether the server forgot the session, fed by the streamable-HTTP responses)
- owner_shutdown::OwnerShutdown (POS: cancels the owner task, for a stdio server never while the SDK is tearing it down)
- session_actor_processing::process_actor_tools (POS: the actor's tool post-processing, shared by start and refresh)
- session_actor_types (POS: queue envelopes, error classification, notification/elicitation builders)
- session_actor_tools (POS: runtime posture enforcement, dynamic refresh, proxy tool builder)

[OUTPUT]
- MCPSessionActor: persistent, self-reconnecting per-server session with
  serialised tool calls, resource reads (ext-apps UI), transport-aware keepalive,
  dynamic execution-layer tool refresh (model-visible proxy tools stay frozen
  after initial start), auth expiry notification, reconnect on request after
  a re-authorization, reconnect at the first request a server refuses for a
  session it forgot, and transparent cross-TTL proxy rebinding.

[POS]
MCP persistent-session layer. Owns one warm Client per server and routes
all tool calls and resource reads through a single task.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from typing import TYPE_CHECKING

from langchain_core.tools import BaseTool

from .auth_state import MCPAuthState
from .config import sanitize_mcp_name_component
from .credential_owner import credential_owner_of
from .owner_shutdown import OwnerShutdown
from .session_actor_processing import process_actor_tools
from .session_actor_tools import (
    build_actor_client_target,
    check_actor_stdio_security_gates,
    enforce_actor_runtime_posture,
    make_actor_proxy_tool,
    refresh_actor_tools,
    resolve_actor_tool,
    serve_actor_queue,
)
from .session_actor_types import (
    _RECONNECT_SIGNAL,
    _REFRESH_SIGNAL,
    _SHUTDOWN,
    MCPActorResolver,
    MCPElicitationHandler,
    _describe_error,
    _extract_instructions,
    _ResourceRead,
    _ServeOutcome,
    _ToolCall,
    _TransientStartError,
    build_elicitation_callback,
    build_notification_handler,
    read_mcp_resource,
)
from .session_loss import SessionLossWatch
from .structured_tool import SafeStructuredTool

if TYPE_CHECKING:
    import httpx2
    from mcp.client._transport import TransportStreams

    from .config import MCPAuthProvider

logger = logging.getLogger(__name__)

_SESSION_START_MAX_ATTEMPTS = 3
_SESSION_START_RETRY_BACKOFF = 0.3
# Extra wait beyond the retry budget for the owner task to report readiness before ``start()`` gives up on it.
_SESSION_START_BUDGET_SLACK = 5.0
_CLOSE_TIMEOUT = 5.0
_RECONNECT_MAX_ATTEMPTS = 5
_RECONNECT_BACKOFF_BASE = 0.5
_RECONNECT_BACKOFF_CAP = 8.0
_RECONNECT_RESET_AFTER = 60.0
_KEEPALIVE_INTERVAL = 180.0
# Transports served over an HTTP client; any other transport is a stdio subprocess.
_REMOTE_TRANSPORTS = frozenset({"sse", "streamable_http"})
_ELICITATION_DEFAULT_TIMEOUT = 300.0


class MCPSessionActor:
    """Owns one persistent, self-healing MCP session for a single server."""

    def __init__(
        self,
        server_name: str,
        connection: dict[str, object],
        *,
        connect_timeout: float = 15.0,
        execute_timeout: float = 120.0,
        max_output_chars: int = 100_000,
        tool_include: list[str] | None = None,
        tool_exclude: list[str] | None = None,
        keepalive_interval: float | None = None,
        auth_provider: MCPAuthProvider | None = None,
        elicitation_handler: MCPElicitationHandler | None = None,
        actor_resolver: MCPActorResolver | None = None,
        auth_state: MCPAuthState | None = None,
    ) -> None:
        self.server_name = server_name
        self.auth_state = auth_state if auth_state is not None else MCPAuthState(server_name)
        self._session_watch = SessionLossWatch(server_name)
        self._connection = connection
        self._connect_timeout = connect_timeout
        self._execute_timeout = execute_timeout
        self._max_output_chars = max_output_chars
        self._tool_include = tool_include
        self._tool_exclude = tool_exclude
        self._auth_provider = auth_provider
        self._elicitation_handler = elicitation_handler
        self._actor_resolver = actor_resolver
        self._security_terminated = False
        remote = str(connection.get("transport", "")).lower() in _REMOTE_TRANSPORTS
        remote_keepalive = float(keepalive_interval) if keepalive_interval is not None else _KEEPALIVE_INTERVAL
        self._keepalive_interval = remote_keepalive if remote else 0.0
        # Only a stdio teardown is shielded by the SDK and must not be interrupted; a remote session end is a network
        # request that a cancel has to be able to cut short.
        self._owner_shutdown = OwnerShutdown(guard_teardown=not remote)

        self._queue: asyncio.Queue[_ToolCall | object] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None
        self._ready = asyncio.Event()
        self._start_error: Exception | None = None
        self._closed = False
        self._http_client: httpx2.AsyncClient | None = None
        self._last_activity = time.time()
        self._tools: dict[str, BaseTool] = {}
        self._proxy_tools: list[BaseTool] = []
        self._instructions: str | None = None

    @property
    def instructions(self) -> str | None:
        """MCP ``initialize`` instructions captured once at startup."""
        return self._instructions

    @property
    def tools(self) -> list[BaseTool]:
        """Actor-routed proxy tools (carry schemas, execute on the warm session)."""
        return list(self._proxy_tools)

    @property
    def last_activity(self) -> float:
        """Wall-clock time of the most recent tool call (for TTL accounting)."""
        return self._last_activity

    @property
    def credential_owner(self) -> str | None:
        """Whose credentials the session presents, or ``None`` when they are shared between agents."""
        return credential_owner_of(self._auth_provider)

    def request_reconnect(self) -> None:
        """Reconnect once the calls already queued are served, so the session starts again under the credentials now.

        The requests of a running session already carry what the auth provider answers (``auth_flow`` reuses an answer
        for a few seconds). What only a reconnect does is end the server-side session opened under the old credentials
        (after a re-authorization as another account its tools and state belong to the old one) and start the new one
        with an empty answer cache. The refusal the old credentials met is forgotten: the next response says whether
        the new ones are accepted.
        """
        self.auth_state.reset()
        self._queue.put_nowait(_RECONNECT_SIGNAL)

    def is_healthy(self) -> bool:
        """True when the owner task is alive and the session started cleanly."""
        return not self._closed and self._start_error is None and self._task is not None and not self._task.done()

    async def start(self) -> None:
        """Open the session and block until tools are ready (or fail loudly)."""
        if self._task is not None:
            return
        self._task = asyncio.create_task(self._run(), name=f"mcp-actor-{self.server_name}")
        self._task.add_done_callback(self._on_owner_done)
        attempts_budget = (self._connect_timeout + _SESSION_START_RETRY_BACKOFF) * _SESSION_START_MAX_ATTEMPTS
        budget = attempts_budget + _SESSION_START_BUDGET_SLACK
        try:
            await asyncio.wait_for(self._ready.wait(), timeout=budget)
        except TimeoutError as exc:
            await self.close()
            raise RuntimeError(f"MCP server '{self.server_name}' did not become ready within {budget:.0f}s") from exc
        except asyncio.CancelledError:
            # The caller gave up and holds no other reference: without this the owner task would go on connecting,
            # and a server that answers late would serve to nobody for the life of the process.
            await self.close()
            raise
        if self._start_error is not None:
            await self.close()
            raise self._start_error

    async def call(self, tool_name: str, params: dict[str, object]) -> object:
        """Submit a tool call to the warm session and await its result."""
        if not self.is_healthy():
            raise RuntimeError(f"MCP session for '{self.server_name}' is not healthy (closed or failed)")
        self._last_activity = time.time()
        future: asyncio.Future[object] = asyncio.get_running_loop().create_future()
        await self._queue.put(_ToolCall(tool_name, params, future))
        return await future

    async def read_resource(self, uri: str) -> bytes:
        """Read a resource by URI from the warm session."""
        if not self.is_healthy():
            raise RuntimeError(f"MCP session for '{self.server_name}' is not healthy (closed or failed)")
        self._last_activity = time.time()
        future: asyncio.Future[object] = asyncio.get_running_loop().create_future()
        await self._queue.put(_ResourceRead(uri, future))
        return await future  # type: ignore[return-value]

    async def close(self) -> None:
        """Signal shutdown, await graceful teardown, fail any pending calls."""
        if self._closed:
            return
        self._closed = True
        if self._task is not None and not self._task.done():
            await self._queue.put(_SHUTDOWN)
            # Only a serving session reads the queue; one that is still connecting has nothing to drain.
            grace = _CLOSE_TIMEOUT if self._ready.is_set() else 0.0
            try:
                await asyncio.wait_for(asyncio.shield(self._task), timeout=grace)
            except (TimeoutError, asyncio.CancelledError):
                self._owner_shutdown.cancel(self._task)
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await self._task
        self._fail_pending(RuntimeError(f"MCP session '{self.server_name}' closed"))
        await self._close_http_client()

    async def _close_http_client(self) -> None:
        """Close any ``httpx2.AsyncClient`` created for the current transport."""
        hc = self._http_client
        if hc is not None:
            self._http_client = None
            with contextlib.suppress(Exception):
                await hc.aclose()

    def _build_elicitation_callback(self) -> object | None:
        """Build an ``elicitation_callback`` for ``mcp.ClientSession``."""
        return build_elicitation_callback(
            self.server_name,
            self._elicitation_handler,
            lambda: _ELICITATION_DEFAULT_TIMEOUT,
        )

    async def _check_stdio_security_gates(self, conn: dict[str, object]) -> None:
        await check_actor_stdio_security_gates(self, conn)

    def _build_client_target(self, conn: dict[str, object]) -> AbstractAsyncContextManager[TransportStreams]:
        return build_actor_client_target(self, conn)

    async def _run(self) -> None:
        """Owner task: establish the session, serve calls, and self-reconnect."""
        from mcp import ClientSession
        from mcp.types import Implementation

        from myrm_agent_harness import __version__

        from .tool_converter import convert_mcp_tools
        from .tool_listing import list_all_mcp_tools

        conn = dict(self._connection)
        start_attempts = 0
        reconnect_failures = 0
        last_error = "not started"

        while not self._closed:
            await self._close_http_client()
            outcome: _ServeOutcome | None = None
            connected_at = 0.0
            try:
                await self._check_stdio_security_gates(conn)
                target = self._build_client_target(conn)
                elicitation_cb = self._build_elicitation_callback()
                client_kwargs: dict[str, object] = {
                    "message_handler": self._make_notification_handler(),
                    "client_info": Implementation(name="myrm-agent", version=__version__),
                }
                if elicitation_cb is not None:
                    client_kwargs["elicitation_callback"] = elicitation_cb
                try:
                    async with self._owner_shutdown.watch(target) as streams:
                        read, write = streams[0], streams[1]
                        async with ClientSession(
                            read,
                            write,
                            **client_kwargs,  # type: ignore[arg-type]
                        ) as client:
                            async with asyncio.timeout(self._connect_timeout):
                                init_result = await client.initialize()
                            async with asyncio.timeout(self._connect_timeout):
                                raw_tools = convert_mcp_tools(
                                    await list_all_mcp_tools(client, server_name=self.server_name),
                                    client.call_tool,
                                    server_name=self.server_name,
                                )
                            if not raw_tools:
                                raise _TransientStartError("no tools enumerated")
                            self._apply_tools(client, raw_tools, init_result)
                            connected_at = time.monotonic()
                            outcome = await self._serve_on(client)
                finally:
                    await self._close_http_client()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                last_error = _describe_error(exc)
                if not self._ready.is_set():
                    start_attempts += 1
                    if self._security_terminated or start_attempts >= _SESSION_START_MAX_ATTEMPTS:
                        await self._close_http_client()
                        self._fail_to_start(last_error)
                        return
                    logger.warning(
                        "MCP session '%s' start failed (attempt %d/%d): %s",
                        self.server_name,
                        start_attempts,
                        _SESSION_START_MAX_ATTEMPTS,
                        last_error,
                    )
                    await asyncio.sleep(_SESSION_START_RETRY_BACKOFF)
                    continue
                reconnect_failures += 1
                if self._security_terminated or reconnect_failures > _RECONNECT_MAX_ATTEMPTS:
                    await self._close_http_client()
                    self._give_up_reconnecting(last_error)
                    return
                logger.warning(
                    "MCP session '%s' connect failed, reconnecting (%d/%d): %s",
                    self.server_name,
                    reconnect_failures,
                    _RECONNECT_MAX_ATTEMPTS,
                    last_error,
                )
                await asyncio.sleep(self._reconnect_backoff(reconnect_failures))
                continue

            if outcome is _ServeOutcome.SHUTDOWN:
                return
            if time.monotonic() - connected_at >= _RECONNECT_RESET_AFTER:
                reconnect_failures = 0
            reconnect_failures += 1
            if reconnect_failures > _RECONNECT_MAX_ATTEMPTS:
                self._give_up_reconnecting(last_error)
                return
            logger.info(
                "MCP session '%s' transport reset, reconnecting (%d/%d)",
                self.server_name,
                reconnect_failures,
                _RECONNECT_MAX_ATTEMPTS,
            )
            await asyncio.sleep(self._reconnect_backoff(reconnect_failures))

    async def _serve_on(self, session: object) -> _ServeOutcome:
        """Serve queued calls on ``session`` until shutdown or a transport break."""
        return await serve_actor_queue(self, session)  # type: ignore[return-value]

    async def _keepalive_ok(self, session: object) -> bool:
        """Probe an idle remote session with a cheap in-band request."""
        try:
            async with asyncio.timeout(self._connect_timeout):
                await session.list_tools()  # type: ignore[attr-defined]
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("MCP session '%s' keepalive failed; reconnecting: %s", self.server_name, exc)
            return False
        return True

    def _enforce_runtime_posture(self, instructions: str | None, processed: list[BaseTool]) -> None:
        enforce_actor_runtime_posture(self, instructions, processed)

    def _apply_tools(
        self,
        client: object,
        raw_tools: Sequence[BaseTool],
        init_result: object | None = None,
    ) -> None:
        """Bind freshly enumerated tools to the live session."""
        processed = process_actor_tools(self, raw_tools)
        instructions: str | None = None
        if not self._ready.is_set():
            instructions = _extract_instructions(init_result)
        self._enforce_runtime_posture(instructions, processed)
        self._tools = {tool.name: tool for tool in processed}
        if not self._ready.is_set():
            self._instructions = instructions
            self._proxy_tools = [self._make_proxy(tool) for tool in processed]
            self._ready.set()

    def _make_notification_handler(self) -> Callable[[object], Awaitable[None]] | None:
        return build_notification_handler(self.server_name, self._queue)

    async def _refresh_tools(self, session: object) -> None:
        await refresh_actor_tools(self, session)

    def _fail_to_start(self, detail: str) -> None:
        """Give up establishing the first session: surface a hard start error."""
        self._start_error = RuntimeError(f"MCP server '{self.server_name}' failed to start: {detail}")
        self._ready.set()
        self._fail_pending(self._start_error)
        self.auth_state.announce()

    def _give_up_reconnecting(self, detail: str) -> None:
        """Reconnect budget exhausted: fail queued calls; the pool rebuilds next."""
        logger.error(
            "MCP session '%s' giving up after %d reconnect attempts: %s",
            self.server_name,
            _RECONNECT_MAX_ATTEMPTS,
            detail,
        )
        self._fail_pending(RuntimeError(f"MCP session '{self.server_name}' reconnect exhausted: {detail}"))
        self.auth_state.announce()

    @staticmethod
    def _reconnect_backoff(attempt: int) -> float:
        """Exponential backoff with a cap for the n-th reconnect attempt."""
        return min(_RECONNECT_BACKOFF_BASE * 2.0 ** (attempt - 1), _RECONNECT_BACKOFF_CAP)

    async def _invoke(self, tool_name: str, params: dict[str, object]) -> object:
        tool = self._resolve_tool(tool_name)
        if tool is None:
            raise RuntimeError(f"MCP tool not found: {self.server_name}.{tool_name}. Available: {sorted(self._tools)}")
        return await self.auth_state.guard_call(tool.ainvoke(params))

    async def _read_resource(self, session: object, uri: str) -> bytes:
        return await read_mcp_resource(session, uri, self._connect_timeout)

    def _resolve_tool(self, tool_name: str) -> BaseTool | None:
        return resolve_actor_tool(self, tool_name)

    def _make_proxy(self, real_tool: BaseTool) -> SafeStructuredTool:
        return make_actor_proxy_tool(self, real_tool)

    def _on_owner_done(self, _task: asyncio.Task[None]) -> None:
        """Owner task ended for any reason — drain so no queued call hangs."""
        self._fail_pending(RuntimeError(f"MCP session '{self.server_name}' ended before the call completed"))

    def _fail_pending(self, error: Exception) -> None:
        while True:
            try:
                item = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            if isinstance(item, (_ToolCall, _ResourceRead)) and not item.future.done():
                item.future.set_exception(error)


__all__ = [
    "_CLOSE_TIMEOUT",
    "_ELICITATION_DEFAULT_TIMEOUT",
    "_KEEPALIVE_INTERVAL",
    "_RECONNECT_BACKOFF_BASE",
    "_RECONNECT_BACKOFF_CAP",
    "_RECONNECT_MAX_ATTEMPTS",
    "_RECONNECT_RESET_AFTER",
    "_RECONNECT_SIGNAL",
    "_REFRESH_SIGNAL",
    "_REMOTE_TRANSPORTS",
    "_SESSION_START_BUDGET_SLACK",
    "_SESSION_START_MAX_ATTEMPTS",
    "_SESSION_START_RETRY_BACKOFF",
    "_SHUTDOWN",
    "MCPActorResolver",
    "MCPElicitationHandler",
    "MCPSessionActor",
    "_ResourceRead",
    "_ServeOutcome",
    "_ToolCall",
    "_TransientStartError",
    "_describe_error",
    "_extract_instructions",
    "sanitize_mcp_name_component",
]
