"""The probe MCP server behind a ``BearerGate``, seen through a fresh production connection pool.

[INPUT]
- auth_gate::BearerGate (POS: the gate that refuses every request whose ``Authorization`` value is not granted)
- live_server (POS: the real loopback probe server and its HTTP endpoint paths)
- toolkits.mcp.connection_manager::MCPConnectionManager (POS: the pool under test)

[OUTPUT]
- GATED_SERVER_NAME: the name the pool knows the probe server by
- Transport: the two HTTP transports the gate can front
- MutableCredential: an auth provider whose current ``Authorization`` value, or none, a test edits, as the user's
  stored token is
- GatedPool: gate, pool and config of one served probe, with ``echo()`` to connect and fetch its ``echo`` tool
- serve_gated: async context manager that serves the probe and tears it and the pool down

[POS]
Harness pytest-only helper so tests of refused, refreshed and rotated credentials share one real server, one real
pool and one way to connect, instead of each rebuilding them.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal

from langchain_core.tools import BaseTool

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


@dataclass(slots=True)
class GatedPool:
    gate: BearerGate
    manager: MCPConnectionManager
    config: MCPConfig

    async def echo(self) -> tuple[MCPConnection, BaseTool]:
        connection = await self.manager.get_connection([self.config])
        [echo] = [tool for tool in connection.tools_by_server[GATED_SERVER_NAME] if tool.name.endswith("__echo")]
        return connection, echo


@asynccontextmanager
async def serve_gated(
    transport: Transport, *, accepted: set[str | None], auth_provider: MCPAuthProvider | None = None
) -> AsyncIterator[GatedPool]:
    """The probe server behind a gate that serves *accepted* ``Authorization`` values, seen through a fresh pool.

    The pool presents what *auth_provider* gives when there is one, otherwise the fixed value ``Bearer granted``.
    """
    server = build_probe_mcp_server()
    gate = BearerGate(server.sse_app() if transport == "sse" else server.streamable_http_app(), accepted)
    live = await start_live_server(gate)
    manager = MCPConnectionManager()
    await manager.start()
    config = MCPConfig(
        name=GATED_SERVER_NAME,
        description="auth probe",
        type=transport,
        url=f"{live.base_url}{HTTP_ENDPOINT_PATH[transport]}",
        headers=None if auth_provider is not None else {"Authorization": _FIXED_AUTHORIZATION},
        auth_provider=auth_provider,
        connect_timeout=5.0,
        execute_timeout=1.0,
    )
    try:
        yield GatedPool(gate, manager, config)
    finally:
        await manager.stop()
        await live.stop()
