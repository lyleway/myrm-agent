"""An ASGI gate in front of a real MCP server, seen through a fresh production connection pool.

[INPUT]
- auth_gate::BearerGate (POS: the gate that refuses every request whose ``Authorization`` value is not granted)
- live_server (POS: the real loopback probe server and its HTTP endpoint paths)
- toolkits.mcp.connection_manager::MCPConnectionManager (POS: the pool under test)

[OUTPUT]
- GATED_SERVER_NAME: the name the pool knows the probe server by
- Transport: the two HTTP transports the gate can front
- MutableCredential: an auth provider whose current ``Authorization`` value, or none, a test edits, as the user's
  stored token is
- OwnedCredential: a ``MutableCredential`` that belongs to one agent and presents ``Bearer <agent>``, as that agent's
  stored secret does
- GatedPool: gate, pool and config of one served server, with ``presenting()`` to ask for it with another auth provider
  and ``tool()`` / ``echo()`` to connect and fetch one of its tools
- serve_behind: async context manager that serves any gate (an ASGI app wrapping a real server) and tears it and the
  pool down
- serve_gated: ``serve_behind`` for the probe (or another server) behind a ``BearerGate``

[POS]
Harness pytest-only helper so tests of refused, refreshed and rotated credentials and of forgotten sessions share one
real server, one real pool and one way to connect, instead of each rebuilding them.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from typing import Literal

from langchain_core.tools import BaseTool
from mcp.server.mcpserver import MCPServer
from starlette.types import ASGIApp

from myrm_agent_harness.toolkits.mcp.config import MCPAuthProvider, MCPConfig
from myrm_agent_harness.toolkits.mcp.connection_manager import MCPConnectionManager
from myrm_agent_harness.toolkits.mcp.connection_pool_types import MCPConnection
from tests.support.mcp_testkit.auth_gate import BearerGate
from tests.support.mcp_testkit.live_server import HTTP_ENDPOINT_PATH, build_probe_mcp_server, start_live_server

GATED_SERVER_NAME = "probe"
_FIXED_AUTHORIZATION = "Bearer granted"

Transport = Literal["streamable_http", "sse"]


class MutableCredential:
    """The credential the user has authorized for the server right now, or ``None`` once they have taken it away."""

    def __init__(self, value: str | None) -> None:
        self.value = value

    async def get_auth_headers(self, server_name: str, server_url: str) -> dict[str, str]:
        return {} if self.value is None else {"Authorization": self.value}


class OwnedCredential(MutableCredential):
    """A credential that belongs to one agent, as the one read from that agent's secrets does."""

    def __init__(self, owner: str) -> None:
        super().__init__(f"Bearer {owner}")
        self.credential_owner = owner


@dataclass(slots=True)
class GatedPool[GateT: ASGIApp]:
    gate: GateT
    manager: MCPConnectionManager
    config: MCPConfig

    def presenting(self, provider: MCPAuthProvider) -> GatedPool[GateT]:
        """The same served probe, asked for by a config that carries *provider*, as every chat builds one."""
        return replace(self, config=self.config.model_copy(update={"headers": None, "auth_provider": provider}))

    async def tool(self, declared: str) -> tuple[MCPConnection, BaseTool]:
        """Connect as a chat does and take the tool the server declares as *declared*."""
        connection = await self.manager.get_connection([self.config])
        [found] = [t for t in connection.tools_by_server[GATED_SERVER_NAME] if t.name.endswith(f"__{declared}")]
        return connection, found

    async def echo(self) -> tuple[MCPConnection, BaseTool]:
        return await self.tool("echo")


@asynccontextmanager
async def serve_behind[GateT: ASGIApp](
    gate: GateT,
    transport: Transport,
    *,
    headers: dict[str, str] | None = None,
    auth_provider: MCPAuthProvider | None = None,
) -> AsyncIterator[GatedPool[GateT]]:
    """Serve *gate*, an ASGI app that wraps a real MCP server, and yield the production pool that reaches it."""
    live = await start_live_server(gate)
    manager = MCPConnectionManager()
    await manager.start()
    config = MCPConfig(
        name=GATED_SERVER_NAME,
        description="gated probe",
        type=transport,
        url=f"{live.base_url}{HTTP_ENDPOINT_PATH[transport]}",
        headers=headers,
        auth_provider=auth_provider,
        connect_timeout=5.0,
        execute_timeout=1.0,
    )
    try:
        yield GatedPool(gate, manager, config)
    finally:
        await manager.stop()
        await live.stop()


@asynccontextmanager
async def serve_gated(
    transport: Transport,
    *,
    accepted: set[str | None],
    auth_provider: MCPAuthProvider | None = None,
    server: MCPServer | None = None,
) -> AsyncIterator[GatedPool[BearerGate]]:
    """The probe server (or *server*) behind a gate that serves *accepted* ``Authorization`` values, seen through a pool.

    The pool presents what *auth_provider* gives when there is one, otherwise the fixed value ``Bearer granted``.
    """
    server = server if server is not None else build_probe_mcp_server()
    gate = BearerGate(server.sse_app() if transport == "sse" else server.streamable_http_app(), accepted)
    headers = None if auth_provider is not None else {"Authorization": _FIXED_AUTHORIZATION}
    async with serve_behind(gate, transport, headers=headers, auth_provider=auth_provider) as served:
        yield served
