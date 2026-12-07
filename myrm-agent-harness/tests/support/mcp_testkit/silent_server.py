"""A loopback server that takes every connection and never answers it: the startup stall of a hung remote MCP server.

[INPUT]
- tests.support.mcp_testkit.live_server::HTTP_ENDPOINT_PATH (POS: the MCP endpoint path of each HTTP transport)

[OUTPUT]
- SilentServer: where to connect for a transport, how many connections the server took and how many of them are still
  open
- serve_silently: host one for the duration of a block

[POS]
Harness pytest-only helper for tests of what a remote server that hangs at startup costs and leaves behind: the
counterpart of ``hung_server.py`` for the HTTP transports. A connection stays open until the client hangs up, so a count
of zero after a stop proves the client released it.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass

from tests.support.mcp_testkit.live_server import HTTP_ENDPOINT_PATH

_READ_CHUNK_BYTES = 4096


@dataclass(slots=True)
class SilentServer:
    """The loopback server's address and what it saw: ``connections`` only grows, ``open_connections`` follows clients."""

    host: str
    port: int
    connections: int = 0
    open_connections: int = 0

    def url_for(self, transport: str) -> str:
        return f"http://{self.host}:{self.port}{HTTP_ENDPOINT_PATH[transport]}"


@asynccontextmanager
async def serve_silently() -> AsyncIterator[SilentServer]:
    """Listen on a free loopback port; every connection is read to its end and answered with nothing."""
    writers: set[asyncio.StreamWriter] = set()
    seen = SilentServer(host="127.0.0.1", port=0)

    async def hold(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        seen.connections += 1
        seen.open_connections += 1
        writers.add(writer)
        try:
            with suppress(ConnectionError):
                while await reader.read(_READ_CHUNK_BYTES):
                    pass
        finally:
            seen.open_connections -= 1
            writers.discard(writer)
            writer.close()

    server = await asyncio.start_server(hold, seen.host, 0)
    seen.port = server.sockets[0].getsockname()[1]
    try:
        yield seen
    finally:
        server.close()
        for writer in list(writers):
            writer.close()
        await server.wait_closed()
