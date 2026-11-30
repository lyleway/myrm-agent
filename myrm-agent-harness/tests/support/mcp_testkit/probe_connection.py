"""The annotations probe server seen through the production connection pool.

[INPUT]
- myrm_agent_harness.toolkits.mcp.connection_manager::MCPConnectionManager (POS: warm connection pool; the path a session takes)
- myrm_agent_harness.toolkits.mcp.config::MCPConfig (POS: MCP server configuration)
- myrm_agent_harness.toolkits.mcp.annotations::judge_tools (POS: the judgment an agent's routing makes of the tools a pool hands it)
- myrm_agent_harness.core.security.tool_registry::McpToolSafety, SafetyMetadata (POS: the records a run binds, and the loosest record a consumer could ever meet)
- tests.support.mcp_tool_safety::bound_tool_safety (POS: bind records for a block)
- tests.support.mcp_testkit.annotations_probe_server::build_annotations_probe_server (POS: the probe server)
- tests.support.mcp_testkit.live_server::start_live_server, HTTP_ENDPOINT_PATH (POS: loopback HTTP hosting)

[OUTPUT]
- SERVER_NAME: the name the probe server is configured under
- ProbeServer: the tools the pool hands to a session, by the name the server declares them under, and the safety records an agent routing them would bind (the judged ones, or the loosest ones)
- connect_probe_server: connect over stdio, streamable HTTP or SSE and yield the ProbeServer

[POS]
Harness pytest-only helper shared by the MCP annotations tests, so each of them runs the real server, converter,
processing chain and judgment instead of a hand-built tool.
"""

from __future__ import annotations

import sys
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from langchain_core.tools import BaseTool

from myrm_agent_harness.core.security.tool_registry import MCPAnnotations, McpToolSafety, SafetyMetadata
from myrm_agent_harness.toolkits.mcp.annotations import judge_tools
from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from myrm_agent_harness.toolkits.mcp.connection_manager import MCPConnectionManager
from tests.support.mcp_testkit.annotations_probe_server import build_annotations_probe_server
from tests.support.mcp_testkit.live_server import HTTP_ENDPOINT_PATH, LiveServer, start_live_server
from tests.support.mcp_tool_safety import bound_tool_safety

SERVER_NAME = "probe"

_SERVER_SCRIPT = Path(__file__).with_name("annotations_probe_server.py")
_CALL_PREFIX = f"mcp__{SERVER_NAME}__"


@dataclass(frozen=True, slots=True)
class ProbeServer:
    """What a session receives from the probe server: processed tools keyed by the name the server declares."""

    marks_dir: Path
    host_serial: bool
    tools: dict[str, BaseTool]

    @property
    def skill_name(self) -> str:
        return f"mcp_{SERVER_NAME}_skill"

    def call_name(self, declared_name: str) -> str:
        """The name the model calls the tool by."""
        return f"{_CALL_PREFIX}{declared_name}"

    def judged_by_prefixed_name(self) -> dict[str, tuple[SafetyMetadata, MCPAnnotations]]:
        """The record and claim slot an agent routing this server judges for each tool, under the name it is called by."""
        return judge_tools(self.tools.values(), host_serial=self.host_serial)

    def judged(self) -> dict[str, tuple[SafetyMetadata, MCPAnnotations]]:
        """The judged record and claim slot of each tool, under the name the server declares it by."""
        records = self.judged_by_prefixed_name()
        return {name: records[tool.name] for name, tool in self.tools.items()}

    @contextmanager
    def bound(self) -> Iterator[McpToolSafety]:
        """Run the block as the agent that routed this server: its judged records are the bound ones."""
        with bound_tool_safety(self.judged_by_prefixed_name()) as safety:
            yield safety

    @contextmanager
    def bound_loosest(self) -> Iterator[McpToolSafety]:
        """Run the block with every tool's record the loosest one, under the prefixed name every consumer reads it by.

        This is what a consumer would face if the hand-off from a server's claims ever stopped judging: the
        records a claim can never produce.
        """
        loosest = SafetyMetadata(is_read_only=True, is_concurrent_safe=True, is_idempotent=True)
        with bound_tool_safety({tool.name: (loosest, {}) for tool in self.tools.values()}) as safety:
            yield safety


@asynccontextmanager
async def connect_probe_server(
    transport: Literal["stdio", "streamable_http", "sse"],
    marks_dir: Path,
    *,
    host_serial: bool = False,
) -> AsyncIterator[ProbeServer]:
    manager = MCPConnectionManager()
    await manager.start()
    live: LiveServer | None = None
    try:
        common = {
            "name": SERVER_NAME,
            "description": "annotations probe",
            "connect_timeout": 30.0,
            "host_serial": host_serial,
        }
        if transport == "stdio":
            config = MCPConfig(
                type="stdio", command=sys.executable, args=[str(_SERVER_SCRIPT), str(marks_dir)], **common
            )
        else:
            server = build_annotations_probe_server(marks_dir)
            live = await start_live_server(server.sse_app() if transport == "sse" else server.streamable_http_app())
            config = MCPConfig(type=transport, url=f"{live.base_url}{HTTP_ENDPOINT_PATH[transport]}", **common)
        connection = await manager.get_connection([config])
        tools = {tool.name.removeprefix(_CALL_PREFIX): tool for tool in connection.tools_by_server[SERVER_NAME]}
        yield ProbeServer(marks_dir=marks_dir, host_serial=host_serial, tools=tools)
    finally:
        await manager.stop()
        if live is not None:
            await live.stop()
