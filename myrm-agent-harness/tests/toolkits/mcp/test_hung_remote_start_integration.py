"""A remote MCP server that takes the connection and never answers is a slow failed start, like a hung stdio one.

Real loopback servers over both HTTP transports through the production pool: one that accepts every connection and
holds it open without a reply. Its start fails slowly, so a caller that can go on without it is refused at once while a
background probe retries it; a start its caller cancels, or a pool that stops, gives the connection back and leaves
neither a session task nor a failure behind.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest

from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from myrm_agent_harness.toolkits.mcp.connection_manager import MCPConnectionManager
from myrm_agent_harness.toolkits.mcp.connection_pool_types import MCPServerState
from myrm_agent_harness.toolkits.mcp.pool_key import pool_key
from tests.support.marked_processes import wait_until
from tests.support.mcp_testkit.gated_pool import Transport
from tests.support.mcp_testkit.silent_server import SilentServer, serve_silently

pytestmark = pytest.mark.integration

_TRANSPORTS: tuple[Transport, ...] = ("streamable_http", "sse")
_SERVER_NAME = "silent"
_CONNECT_LIMIT_S = 1.0
# The first start tries three times, and an attempt lasts at least the connect limit.
_FIRST_START_FLOOR_S = 3.0
# The one-second cooldown after a failed start has passed.
_COOLDOWN_PASSED_S = 1.1
_RELEASE_BUDGET_S = 15.0
# Longer than the pause between two attempts of a start that is still going on.
_NO_MORE_CONNECTS_S = 1.5


@asynccontextmanager
async def _serve(transport: Transport) -> AsyncIterator[tuple[MCPConnectionManager, MCPConfig, SilentServer]]:
    """A fresh production pool and the config of the silent server over *transport*."""
    async with serve_silently() as silent:
        manager = MCPConnectionManager()
        await manager.start()
        config = MCPConfig(
            name=_SERVER_NAME, type=transport, url=silent.url_for(transport), connect_timeout=_CONNECT_LIMIT_S
        )
        try:
            yield manager, config, silent
        finally:
            await manager.stop()


def _session_task_alive() -> bool:
    return any(task.get_name() == f"mcp-actor-{_SERVER_NAME}" and not task.done() for task in asyncio.all_tasks())


@pytest.mark.parametrize("transport", _TRANSPORTS)
async def test_a_remote_server_that_never_answers_is_deferred_and_retried_in_the_background(
    transport: Transport,
) -> None:
    async with _serve(transport) as (manager, config, silent):
        started = time.monotonic()
        with pytest.raises(RuntimeError):
            await manager.get_connection([config], defer_slow_failures=True)
        assert time.monotonic() - started >= _FIRST_START_FLOOR_S
        assert manager._backoff.slow_failure_error(pool_key([config])) is not None
        connections_of_the_first_start = silent.connections

        await asyncio.sleep(_COOLDOWN_PASSED_S)
        started = time.monotonic()
        with pytest.raises(RuntimeError, match="retried in the background"):
            await manager.get_connection([config], defer_slow_failures=True)
        assert time.monotonic() - started < _CONNECT_LIMIT_S

        await wait_until(lambda: silent.connections > connections_of_the_first_start, timeout=30.0)
        await manager.stop()  # the probe is in flight

        await wait_until(lambda: silent.open_connections == 0, timeout=_RELEASE_BUDGET_S)
        assert not _session_task_alive()


@pytest.mark.parametrize("transport", _TRANSPORTS)
async def test_cancelling_the_start_of_a_remote_server_that_never_answers_releases_its_connection(
    transport: Transport,
) -> None:
    async with _serve(transport) as (manager, config, silent):
        start = asyncio.create_task(manager.get_connection([config]))
        await wait_until(lambda: silent.open_connections >= 1, timeout=10.0)

        start.cancel()
        with pytest.raises(asyncio.CancelledError):
            await start

        await wait_until(lambda: silent.open_connections == 0, timeout=_RELEASE_BUDGET_S)
        assert not _session_task_alive()
        connections_after_release = silent.connections
        await asyncio.sleep(_NO_MORE_CONNECTS_S)
        assert silent.connections == connections_after_release, "the cancelled start went on to connect again"
        assert manager._backoff.slow_failure_error(pool_key([config])) is None
        assert manager.get_server_runtime_status(_SERVER_NAME)["state"] == MCPServerState.OFFLINE.value
