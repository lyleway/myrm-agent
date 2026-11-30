"""Two configs that differ only in a limit the session enforces are not served by one session.

The pool hands out one warm session per distinct config. A call limit, an output limit and a connect limit are enforced
by the session itself, so a config asking for another limit has to get a session that enforces it: sharing the earlier
config's session would silently give the later config the earlier config's limit, whichever of the two connected first.
These tests run the production pool against a real loopback server over both HTTP transports.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from langchain_core.tools import BaseTool
from mcp.server.mcpserver import MCPServer

from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from myrm_agent_harness.toolkits.mcp.connection_manager import MCPConnectionManager
from myrm_agent_harness.toolkits.mcp.connection_pool_types import MCPConnection
from myrm_agent_harness.toolkits.mcp.errors import MCPToolFailure
from tests.support.mcp_testkit.gated_pool import Transport
from tests.support.mcp_testkit.live_server import HTTP_ENDPOINT_PATH, start_live_server

_TRANSPORTS: tuple[Transport, ...] = ("streamable_http", "sse")
_SERVER_NAME = "limits"
_BLOB_CHARS = 5000
_TRUNCATION_NOTICE = "Output truncated: showing first 1,000 of"
_SHORT_CALL_LIMIT = 1.0
_LONG_CALL_LIMIT = 30.0
_PAUSE_SECONDS = 1.5


def _text(result: object) -> str:
    return result if isinstance(result, str) else str(result)


def _build_limits_server() -> MCPServer:
    server = MCPServer("limits-probe")

    @server.tool()
    async def pause(seconds: float) -> str:
        await asyncio.sleep(seconds)
        return "paused"

    @server.tool()
    def blob(size: int) -> str:
        return "x" * size

    return server


@asynccontextmanager
async def _serve(transport: Transport) -> AsyncIterator[tuple[MCPConnectionManager, str]]:
    """The limits server behind a fresh production pool: the pool and the endpoint URL."""
    server = _build_limits_server()
    live = await start_live_server(server.sse_app() if transport == "sse" else server.streamable_http_app())
    manager = MCPConnectionManager()
    await manager.start()
    try:
        yield manager, f"{live.base_url}{HTTP_ENDPOINT_PATH[transport]}"
    finally:
        await manager.stop()
        await live.stop()


def _config(transport: Transport, url: str, **overrides: object) -> MCPConfig:
    fields: dict[str, object] = {
        "name": _SERVER_NAME,
        "description": "limits probe",
        "type": transport,
        "url": url,
        "connect_timeout": 5.0,
        **overrides,
    }
    return MCPConfig(**fields)


async def _connect(
    manager: MCPConnectionManager, config: MCPConfig, declared_tool: str
) -> tuple[MCPConnection, BaseTool]:
    connection = await manager.get_connection([config])
    [tool] = [tool for tool in connection.tools_by_server[_SERVER_NAME] if tool.name.endswith(f"__{declared_tool}")]
    return connection, tool


@pytest.mark.parametrize("transport", _TRANSPORTS)
class TestConfigsThatAskForDifferentLimits:
    async def test_a_longer_call_limit_is_not_cut_short_by_the_session_of_a_shorter_one(
        self, transport: Transport
    ) -> None:
        async with _serve(transport) as (manager, url):
            short = _config(transport, url, execute_timeout=_SHORT_CALL_LIMIT)
            long = _config(transport, url, execute_timeout=_LONG_CALL_LIMIT)

            short_connection, pause_short = await _connect(manager, short, "pause")
            long_connection, pause_long = await _connect(manager, long, "pause")

            assert short_connection is not long_connection
            timed_out = await pause_short.ainvoke({"seconds": _PAUSE_SECONDS})
            assert isinstance(timed_out, MCPToolFailure)
            assert f"timed out after {_SHORT_CALL_LIMIT}s" in timed_out
            assert "paused" in _text(await pause_long.ainvoke({"seconds": _PAUSE_SECONDS}))

    async def test_a_larger_output_limit_gets_the_whole_result_not_the_cut_of_a_smaller_one(
        self, transport: Transport
    ) -> None:
        async with _serve(transport) as (manager, url):
            tight = _config(transport, url, max_output_chars=1000)
            roomy = _config(transport, url, max_output_chars=100_000)

            tight_connection, blob_tight = await _connect(manager, tight, "blob")
            roomy_connection, blob_roomy = await _connect(manager, roomy, "blob")

            assert tight_connection is not roomy_connection
            assert _TRUNCATION_NOTICE in _text(await blob_tight.ainvoke({"size": _BLOB_CHARS}))
            whole = _text(await blob_roomy.ainvoke({"size": _BLOB_CHARS}))
            assert "x" * _BLOB_CHARS in whole
            assert _TRUNCATION_NOTICE not in whole


@pytest.mark.parametrize("transport", _TRANSPORTS)
class TestConfigsThatAskForTheSameLimits:
    async def test_they_share_one_session_whatever_else_differs_between_them(self, transport: Transport) -> None:
        async with _serve(transport) as (manager, url):
            first = _config(transport, url, execute_timeout=_LONG_CALL_LIMIT, description="First description")
            second = _config(transport, url, execute_timeout=_LONG_CALL_LIMIT, description="Second description")

            first_connection, _ = await _connect(manager, first, "pause")
            second_connection, _ = await _connect(manager, second, "pause")

            assert first_connection is second_connection
