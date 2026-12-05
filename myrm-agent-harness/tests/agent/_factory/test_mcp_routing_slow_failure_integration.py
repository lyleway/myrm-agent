"""Integration proof: a stdio server that hangs at startup stalls one assembly, not every later one.

Real stdio processes through the production pool: a server that spawns and then never answers ``initialize`` next to a
healthy one. Without the deferral every assembly waits through the hung server's whole start budget again; with it the
first assembly pays once and the later ones go on at once while one background probe retries the start.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from myrm_agent_harness.agent._factory.mcp_routing import McpDiscovery, discover_mcp_servers
from myrm_agent_harness.toolkits.mcp import startup_probe
from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from myrm_agent_harness.toolkits.mcp.connection_manager import MCPConnectionManager
from myrm_agent_harness.toolkits.mcp.pool_key import pool_key
from myrm_agent_harness.toolkits.mcp.session_actor import _SESSION_START_MAX_ATTEMPTS
from tests.support.marked_processes import wait_until
from tests.support.mcp_testkit.hung_server import HungServer

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform == "win32", reason="asserts POSIX process teardown"),
]

_HEALTHY_SERVER = """
from mcp.server.mcpserver import MCPServer

server = MCPServer("healthy")


@server.tool()
def ping() -> str:
    return "pong"


if __name__ == "__main__":
    server.run(transport="stdio")
"""

# One attempt of the hung server's start lasts its connect limit (one second); three attempts are made.
_HUNG_START_FLOOR = 3.0
# The one-second cooldown after a failed start has passed.
_COOLDOWN_PASSED_S = 1.1


@pytest.fixture
def _reset_manager() -> Iterator[None]:
    MCPConnectionManager._instance = None
    yield
    MCPConnectionManager._instance = None


@pytest.fixture
def hung(tmp_path: Path) -> Iterator[HungServer]:
    server = HungServer(tmp_path)
    yield server
    server.kill()


@pytest.fixture
def healthy(tmp_path: Path) -> MCPConfig:
    script = tmp_path / "healthy.py"
    script.write_text(_HEALTHY_SERVER, encoding="utf-8")
    return MCPConfig(name="healthy", type="stdio", command=sys.executable, args=[str(script)], connect_timeout=30.0)


def _tool_names(discovery: McpDiscovery) -> list[str]:
    return [tool.name for server in discovery.servers for tool in server.tools]


async def test_the_first_assembly_pays_for_a_hung_server_once_and_a_probe_retries_it_in_the_background(
    healthy: MCPConfig, hung: HungServer, _reset_manager: None, caplog: pytest.LogCaptureFixture
) -> None:
    configs = [healthy, hung.config]
    manager = await MCPConnectionManager.get_instance()
    try:
        with caplog.at_level(logging.INFO, logger=startup_probe.logger.name):
            started = time.monotonic()
            first = await discover_mcp_servers(configs)
            first_build = time.monotonic() - started
            assert [server.config.name for server in first.servers] == ["healthy"]
            assert first_build >= _HUNG_START_FLOOR, "the hung server must have kept the first assembly waiting"
            assert manager._backoff.slow_failure_error(pool_key([hung.config])) is not None
            first_assembly_spawns = hung.spawned
            assert first_assembly_spawns > 0

            await asyncio.sleep(_COOLDOWN_PASSED_S)
            started = time.monotonic()
            second, third = await discover_mcp_servers(configs), await discover_mcp_servers(configs)
            later_builds = time.monotonic() - started

            assert later_builds < first_build / 3, f"later: {later_builds:.1f}s, first: {first_build:.1f}s"
            assert _tool_names(second) == _tool_names(third) == _tool_names(first) == ["mcp__healthy__ping"]
            assert caplog.text.count("[MCPStartupProbe] Retrying") == 1, "one probe serves both assemblies"

            await wait_until(lambda: "[MCPStartupProbe] Background start of" in caplog.text, timeout=60.0)
        # Had either later assembly started the server itself, it would add a whole start of its own to this count.
        assert first_assembly_spawns < hung.spawned <= first_assembly_spawns + _SESSION_START_MAX_ATTEMPTS
    finally:
        await manager.stop()

    assert not hung.running()


async def test_stopping_the_pool_cancels_a_probe_in_flight_and_leaves_no_process(
    hung: HungServer, _reset_manager: None
) -> None:
    manager = await MCPConnectionManager.get_instance()
    manager._backoff.record_failure(pool_key([hung.config]), "hung earlier", (hung.config.name,), slow=True)
    await asyncio.sleep(_COOLDOWN_PASSED_S)
    try:
        discovery = await discover_mcp_servers([hung.config])
        assert discovery.servers == []
        await wait_until(lambda: hung.spawned >= 1, timeout=30.0)  # the probe has spawned the hung server
        assert hung.running()
    finally:
        await manager.stop()

    assert not hung.running()
