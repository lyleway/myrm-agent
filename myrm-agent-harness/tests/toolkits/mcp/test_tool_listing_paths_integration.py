"""A paginating stdio server is seen whole on every discovery path, and a refresh never shrinks the tool table.

The server is a real subprocess that cuts its seven tools into pages of three, so each path runs the production
transport and the SDK's real cursor handling.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from mcp.types import ListToolsResult, PaginatedRequestParams, Tool

from myrm_agent_harness.toolkits.mcp.agent import MCPAgent
from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from myrm_agent_harness.toolkits.mcp.connection_manager import MCPConnectionManager
from myrm_agent_harness.toolkits.mcp.session_actor import MCPSessionActor
from myrm_agent_harness.toolkits.mcp.session_actor_tools import refresh_actor_tools

_NAMES = [f"t{i}" for i in range(7)]

_PAGED_SERVER_SRC = """
import anyio
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

NAMES = [f"t{i}" for i in range(7)]
PAGE_SIZE = 3


async def list_tools(ctx, params):
    start = int(params.cursor) if params is not None and params.cursor else 0
    end = start + PAGE_SIZE
    return types.ListToolsResult(
        tools=[types.Tool(name=name, input_schema={"type": "object"}) for name in NAMES[start:end]],
        next_cursor=str(end) if end < len(NAMES) else None,
    )


async def call_tool(ctx, params):
    return types.CallToolResult(content=[types.TextContent(type="text", text="ran:" + params.name)])


server = Server("pagprobe", on_list_tools=list_tools, on_call_tool=call_tool)


async def main():
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


anyio.run(main)
"""


@pytest.fixture
def paged_config(tmp_path: Path) -> MCPConfig:
    script = tmp_path / "paged_server.py"
    script.write_text(_PAGED_SERVER_SRC, encoding="utf-8")
    return MCPConfig(
        name="pagprobe",
        type="stdio",
        command=sys.executable,
        args=[str(script)],
        description="paginating stdio probe",
        connect_timeout=30.0,
    )


@pytest.mark.asyncio
async def test_one_shot_enumeration_sees_every_page(paged_config: MCPConfig) -> None:
    tools = await MCPAgent().get_tools([paged_config])

    assert sorted(tool.name for tool in tools) == sorted(f"mcp__pagprobe__{name}" for name in _NAMES)


@pytest.mark.asyncio
async def test_pooled_session_exposes_and_runs_a_tool_from_the_last_page(paged_config: MCPConfig) -> None:
    MCPConnectionManager._instance = None
    manager = await MCPConnectionManager.get_instance()
    try:
        conn = await manager.get_connection([paged_config])

        assert len(conn.tools_by_server["pagprobe"]) == len(_NAMES)
        assert "ran:t6" in str(await conn.call("pagprobe", "t6", {}))
    finally:
        await manager.stop()
        MCPConnectionManager._instance = None


class _RefreshSession:
    """A session whose ``tools/list`` answers from ``pages`` and can stop answering at one of them."""

    def __init__(self, pages: list[list[str]], *, fail_on_page: int | None = None) -> None:
        self._pages = pages
        self._fail_on_page = fail_on_page
        self.call_tool = AsyncMock()

    async def list_tools(self, *, params: PaginatedRequestParams | None = None) -> ListToolsResult:
        index = int(params.cursor) if params is not None and params.cursor else 0
        if index == self._fail_on_page:
            raise ConnectionError("server went away")
        return ListToolsResult(
            tools=[Tool(name=name, input_schema={"type": "object"}) for name in self._pages[index]],
            next_cursor=str(index + 1) if index + 1 < len(self._pages) else None,
        )


def _running_actor(old_names: list[str]) -> MCPSessionActor:
    actor = MCPSessionActor("srv", {"transport": "stdio"})
    actor._tools = {f"mcp__srv__{name}": object() for name in old_names}  # type: ignore[misc]
    return actor


@pytest.mark.asyncio
async def test_a_refresh_replaces_the_executable_tools_with_the_whole_catalogue() -> None:
    actor = _running_actor(["t0", "t1", "t2"])

    await refresh_actor_tools(actor, _RefreshSession([["t0", "t1", "t2"], ["t3", "t4"]]))

    assert set(actor._tools) == {f"mcp__srv__t{i}" for i in range(5)}


@pytest.mark.asyncio
async def test_a_refresh_that_cannot_finish_keeps_the_previous_tools(caplog: pytest.LogCaptureFixture) -> None:
    actor = _running_actor(["t0", "t1", "t2", "t3", "t4"])
    before = dict(actor._tools)

    with caplog.at_level("WARNING"):
        await refresh_actor_tools(actor, _RefreshSession([["t0", "t1", "t2"], ["t3", "t4"]], fail_on_page=1))

    assert actor._tools == before
    assert "dynamic tool refresh failed" in caplog.text
