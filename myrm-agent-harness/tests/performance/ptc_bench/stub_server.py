"""A stdio MCP server that serves a fixed tool list, started as a child process by the benchmark.

[INPUT]
- mcp.server.lowlevel::Server (POS: the MCP server that answers ``initialize`` and ``tools/list`` with the schemas it is given)
- argv: the server name and the path of a JSON file holding ``[{"name", "description", "input_schema"}, ...]``

[OUTPUT]
- script entry: ``python stub_server.py <name> <tools.json>``

[POS]
The low-level server serves each tool's JSON schema exactly as written, which the benchmark needs because its catalogs
prescribe the schemas. Calls answer ``ok``: the offline measurements read tool lists and never call a tool.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import anyio
from mcp import types
from mcp.server import ServerRequestContext
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server


def _load_tools(path: str) -> list[types.Tool]:
    records = json.loads(Path(path).read_text(encoding="utf-8"))
    return [types.Tool(name=r["name"], description=r["description"], input_schema=r["input_schema"]) for r in records]


async def _serve(name: str, tools: list[types.Tool]) -> None:
    async def list_tools(
        _context: ServerRequestContext[dict[str, object]], _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=tools)

    async def call_tool(
        _context: ServerRequestContext[dict[str, object]], _params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        return types.CallToolResult(content=[types.TextContent(type="text", text="ok")])

    server = Server(name, on_list_tools=list_tools, on_call_tool=call_tool)
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    anyio.run(_serve, sys.argv[1], _load_tools(sys.argv[2]))
