"""PTC asyncio RPC server.

[INPUT]
- .models::PtcConfig, PtcRpcRequest, PtcRpcResponse (POS: Protocol models)
- .dispatcher::PtcDispatcher (POS: Tool execution delegate)

[OUTPUT]
- PtcRpcServer: Ephemeral UDS/TCP server for a single PTC session

[POS]
Asyncio-based RPC server that listens on a UDS (or TCP on Windows) socket.
Receives tool-call requests from the child process, dispatches them through
the agent middleware chain, and returns results. One server per execution.
Only an authenticated request spends the call budget, and a call whose client
closes its end before the answer is cancelled.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import os
import secrets
import struct
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.code_execution.ptc.models import (
    PtcConfig,
    PtcRpcRequest,
    PtcRpcResponse,
)

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.code_execution.ptc.dispatcher import (
        PtcDispatcher,
    )

logger = logging.getLogger(__name__)

_HEADER_SIZE = 4  # uint32 big-endian length prefix
_DRAIN_CHUNK = 4096


async def _closed_by_peer(reader: asyncio.StreamReader) -> None:
    """Finish once the peer has closed its end, or the connection was reset (the read raises).

    Bytes sent after the request are discarded.
    """
    while await reader.read(_DRAIN_CHUNK):
        pass


class PtcRpcServer:
    """Ephemeral RPC server for one PTC execution session.

    Lifecycle:
        server = PtcRpcServer(config, dispatcher)
        await server.start()
        # ... run child process ...
        await server.stop()
    """

    def __init__(self, config: PtcConfig, dispatcher: PtcDispatcher) -> None:
        self._config = config
        self._dispatcher = dispatcher
        self._server: asyncio.Server | None = None
        self._socket_path: str = ""
        self._tcp_port: int = 0
        self._use_tcp = sys.platform == "win32"
        self._call_count = 0
        self._active_connections: set[asyncio.Task[None]] = set()
        self.auth_token: str = secrets.token_urlsafe(32)

    @property
    def socket_path(self) -> str:
        """UDS socket path (empty if TCP mode)."""
        return self._socket_path

    @property
    def tcp_port(self) -> int:
        """TCP port (0 if UDS mode)."""
        return self._tcp_port

    @property
    def call_count(self) -> int:
        """Number of tool calls processed so far."""
        return self._call_count

    @property
    def dispatcher(self) -> PtcDispatcher:
        """The dispatcher handling tool calls."""
        return self._dispatcher

    async def start(self) -> None:
        """Start the RPC server and begin accepting connections."""
        if self._use_tcp:
            self._server = await asyncio.start_server(self._handle_connection, "127.0.0.1", 0)
            sockets = self._server.sockets
            if sockets:
                self._tcp_port = sockets[0].getsockname()[1]
            logger.debug("PTC RPC server listening on TCP port %d", self._tcp_port)
        else:
            # Private per-PID directory: another local user must not be able to
            # pre-create or connect to this socket. umask applies at creation, so
            # there is no window between mkdir and chmod where a co-tenant could
            # open a directory fd.
            socket_dir = Path(tempfile.gettempdir()) / f"myrm_ptc-{os.getpid()}"
            previous_umask = os.umask(0o077)
            try:
                socket_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            finally:
                os.umask(previous_umask)
            with contextlib.suppress(OSError):
                os.chmod(socket_dir, 0o700)
            self._socket_path = str(socket_dir / f"ptc_{os.getpid()}_{id(self)}.sock")
            if Path(self._socket_path).exists():
                Path(self._socket_path).unlink()

            self._server = await asyncio.start_unix_server(self._handle_connection, path=self._socket_path)
            os.chmod(self._socket_path, 0o600)
            logger.debug("PTC RPC server listening on UDS %s", self._socket_path)

    async def stop(self) -> None:
        """Shut down the server and clean up.

        Calls still in flight are cancelled before the wait for the server to close: since Python 3.12
        that wait ends only when every connection handler has finished.
        """
        if self._server:
            self._server.close()

        for task in self._active_connections:
            task.cancel()
        if self._active_connections:
            await asyncio.gather(*self._active_connections, return_exceptions=True)
        self._active_connections.clear()

        if self._server:
            await self._server.wait_closed()
            self._server = None

        if self._socket_path and Path(self._socket_path).exists():
            with contextlib.suppress(OSError):
                Path(self._socket_path).unlink()

    def get_child_env(self) -> dict[str, str]:
        """Return env vars that the child process needs to connect."""
        env: dict[str, str] = {}
        if self._use_tcp:
            env["_MYRM_PTC_PORT"] = str(self._tcp_port)
        else:
            env["_MYRM_PTC_SOCKET"] = self._socket_path
        env["_MYRM_PTC_TIMEOUT"] = str(self._config.timeout_seconds)
        env["_MYRM_PTC_TOKEN"] = self.auth_token
        return env

    async def _handle_connection(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        """Handle a single RPC connection (one request per connection)."""
        task = asyncio.current_task()
        if task:
            self._active_connections.add(task)

        try:
            header = await asyncio.wait_for(
                reader.readexactly(_HEADER_SIZE),
                timeout=self._config.timeout_seconds,
            )
            msg_len = struct.unpack("!I", header)[0]

            if msg_len > 10 * 1024 * 1024:  # 10MB sanity limit
                await self._send_response(
                    writer,
                    PtcRpcResponse(error="Request too large"),
                )
                return

            data = await asyncio.wait_for(
                reader.readexactly(msg_len),
                timeout=self._config.timeout_seconds,
            )

            try:
                request = PtcRpcRequest.model_validate_json(data)
            except Exception as e:
                await self._send_response(
                    writer,
                    PtcRpcResponse(error=f"Invalid request: {e}"),
                )
                return

            # Only an authenticated call spends the budget: a peer that cannot present the
            # token must not be able to use up the calls the script is allowed to make.
            if not self._authorize(request.auth_token):
                logger.warning("PTC RPC request rejected: invalid or missing auth token")
                await self._send_response(
                    writer,
                    PtcRpcResponse(error="Unauthorized: invalid or missing auth token"),
                )
                return
            if self._call_count >= self._config.max_tool_calls:
                await self._send_response(
                    writer,
                    PtcRpcResponse(error=f"Tool call limit reached ({self._config.max_tool_calls})"),
                )
                return
            self._call_count += 1
            response = await self._dispatch_while_connected(reader, request)
            if response is None:
                logger.debug("PTC RPC client left before %s answered; the call was cancelled", request.tool)
                return
            await self._send_response(writer, response)

        except TimeoutError:
            logger.warning("PTC RPC connection timed out")
            with contextlib.suppress(Exception):
                await self._send_response(
                    writer,
                    PtcRpcResponse(error="Request timed out"),
                )
        except (ConnectionError, asyncio.IncompleteReadError):
            logger.debug("PTC RPC client disconnected")
        except Exception as e:
            logger.error("PTC RPC server error: %s", e, exc_info=True)
            with contextlib.suppress(Exception):
                await self._send_response(
                    writer,
                    PtcRpcResponse(error=f"Internal server error: {type(e).__name__}"),
                )
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            if task:
                self._active_connections.discard(task)

    async def _dispatch_while_connected(
        self,
        reader: asyncio.StreamReader,
        request: PtcRpcRequest,
    ) -> PtcRpcResponse | None:
        """Run one call; cancel it and return None when the client closes its end first.

        The client sends one request and keeps the connection open until it has read the answer, so
        end-of-stream while the call runs means nobody is left to receive the result. A tool body
        already running in a worker thread cannot be interrupted: its result is dropped.
        """
        call = asyncio.ensure_future(self._dispatcher.dispatch(request))
        gone = asyncio.ensure_future(_closed_by_peer(reader))
        try:
            await asyncio.wait({call, gone}, return_when=asyncio.FIRST_COMPLETED)
            return call.result() if call.done() else None
        finally:
            call.cancel()
            gone.cancel()
            await asyncio.gather(call, gone, return_exceptions=True)

    @staticmethod
    async def _send_response(
        writer: asyncio.StreamWriter,
        response: PtcRpcResponse,
    ) -> None:
        """Serialize and send a response with length prefix."""
        payload = json.dumps(response.model_dump(exclude_none=True)).encode("utf-8")
        header = struct.pack("!I", len(payload))
        writer.write(header + payload)
        await writer.drain()

    def _authorize(self, token: str | None) -> bool:
        """Constant-time bearer-token check for child-process requests."""
        if not token:
            return False
        return hmac.compare_digest(token, self.auth_token)
