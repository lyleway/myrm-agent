"""Where the offline benchmark gets tools from: an OpenAPI document and real stdio MCP servers.

[INPUT]
- .catalog::ToolSpec (POS: the deterministic tool surface)
- .openapi_spec::build_openapi_spec (POS: the surface as an OpenAPI document)
- .stub_server (POS: the child process that serves one group's tools over stdio)
- toolkits.openapi_bridge::OpenAPIBridge, OpenAPIServiceConfig (POS: turns an OpenAPI document into tools)
- toolkits.mcp.connection_manager::MCPConnectionManager (POS: pooled MCP sessions, the layer routing reads tools through)

[OUTPUT]
- openapi_tools(): the tools the OpenAPI bridge makes of the surface's first N operations
- stdio_fleet(): one real MCP server per group of tools, as the configs routing connects to

[POS]
A catalog reaches the measurements the way a deployed one reaches an agent: as MCP servers that answer ``initialize`` and
``tools/list`` from a child process, read through the connection pool by ``discover_mcp_servers``. Nothing is read from the
specs directly, so the tools measured passed the same adapter and connection code a real server's tools do. The pool is a
process singleton with no reset, so the fleet clears it before it starts and after it stops.
"""

from __future__ import annotations

import json
import sys
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

from langchain_core.tools import BaseTool

from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from myrm_agent_harness.toolkits.mcp.connection_manager import MCPConnectionManager
from myrm_agent_harness.toolkits.openapi_bridge import OpenAPIBridge, OpenAPIServiceConfig
from tests.performance.ptc_bench.catalog import ToolSpec
from tests.performance.ptc_bench.openapi_spec import build_openapi_spec

_STUB_SERVER = Path(__file__).with_name("stub_server.py")


async def openapi_tools(operations: int) -> list[BaseTool]:
    config = OpenAPIServiceConfig(
        name="bench",
        spec_content=build_openapi_spec(operations),
        base_url="https://api.benchmark.test",
    )
    return await OpenAPIBridge().get_tools(config)


@asynccontextmanager
async def stdio_fleet(groups: Mapping[str, Sequence[ToolSpec]], workdir: Path) -> AsyncIterator[list[MCPConfig]]:
    """One child-process MCP server per group, named after it, each serving its group's tools."""
    configs: list[MCPConfig] = []
    for name, specs in groups.items():
        catalog = workdir / f"{name}.tools.json"
        catalog.write_text(
            json.dumps([{"name": s.name, "description": s.description, "input_schema": s.input_schema} for s in specs]),
            encoding="utf-8",
        )
        configs.append(
            MCPConfig(
                name=name,
                type="stdio",
                command=sys.executable,
                args=[str(_STUB_SERVER), name, str(catalog)],
                description=f"Tools of the {name} API",
                connect_timeout=60.0,
            )
        )
    MCPConnectionManager._instance = None
    manager = await MCPConnectionManager.get_instance()
    try:
        yield configs
    finally:
        await manager.stop()
        MCPConnectionManager._instance = None
