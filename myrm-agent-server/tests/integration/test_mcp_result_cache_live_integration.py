"""Live integration: the result cache of a direct MCP tool, set by the server's own config, on a real stdio server.

[INPUT]
- app.services.agent.mcp_runtime_prepare::prepare_mcp_configs_for_runtime (POS: the config the runtime connects with)
- myrm_agent_harness.agent._factory.external_tools::route_external_tools (POS: offers each direct tool behind the result cache)
- myrm_agent_harness.agent.skills.mcp.tool_name_utils::mcp_tool_short_name (POS: the name a user writes in ``cacheable_tools``)
- myrm_agent_harness.core.context_vars::chat_id_var (POS: the session key every cache bucket is scoped by)

[OUTPUT]
- Fails when a tool named in ``cacheable_tools`` under a positive ``cache_ttl_seconds`` runs again in the same chat, when a tool
  that is not named is answered from the cache, when one chat is answered with a result another chat cached, when a zero or
  absent TTL still caches, or when a read stays cached after a write that follows it.

[POS]
``tests/agent/skills/mcp`` and ``tests/agent/_factory`` pin the policy and the wrapper against stand-ins for the tool. This module
runs a real server process whose tool counts its own runs, so a repeated answer can only come from the cache.
"""

from __future__ import annotations

import sys
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from langchain_core.tools import BaseTool
from myrm_agent_harness.agent._factory.external_tools import route_external_tools
from myrm_agent_harness.agent.skills.mcp.tool_name_utils import mcp_tool_short_name
from myrm_agent_harness.agent.types import AgentRuntimeSpec
from myrm_agent_harness.core.context_vars import chat_id_var
from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from myrm_agent_harness.toolkits.mcp.connection_manager import MCPConnectionManager

_SERVER = """
from mcp.server import MCPServer

server = MCPServer("cache-probe")
runs = 0


@server.tool()
def stamp() -> str:
    \"\"\"Return how many times this tool has run in this server process.\"\"\"
    global runs
    runs += 1
    return f"run-{runs}"


@server.tool()
def bump() -> str:
    \"\"\"A write: a server only says so, the cache has no way to tell, so it is never named in cacheable_tools.\"\"\"
    return "bumped"


if __name__ == "__main__":
    server.run(transport="stdio")
"""


@pytest.fixture(autouse=True)
def _fresh_manager() -> Iterator[None]:
    MCPConnectionManager._instance = None
    yield
    MCPConnectionManager._instance = None


@asynccontextmanager
async def _tools(
    tmp_path: Path, *, cache_ttl_seconds: int | None = None, cacheable_tools: list[str] | None = None
) -> AsyncIterator[dict[str, BaseTool]]:
    """The tools of a freshly started server by short name, routed the way an agent turn is given them."""
    from app.services.agent.mcp_runtime_prepare import prepare_mcp_configs_for_runtime

    script = tmp_path / "cache_probe.py"
    script.write_text(_SERVER, encoding="utf-8")
    config = MCPConfig(
        name="cache-probe",
        type="stdio",
        command=sys.executable,
        args=[str(script)],
        connect_timeout=45.0,
        cache_ttl_seconds=cache_ttl_seconds,
        cacheable_tools=cacheable_tools,
    )
    prepared = await prepare_mcp_configs_for_runtime(None, [config])
    manager = await MCPConnectionManager.get_instance()
    try:
        spec = AgentRuntimeSpec(agent_id="cache-probe", name="cache-probe", system_prompt="", mcp_servers=prepared)
        routed = await route_external_tools(spec, script_execution=True, context_window=None)
        yield {mcp_tool_short_name(tool.name): tool for tool in routed.direct_tools}
    finally:
        await manager.stop()


async def _call_in_chat(tool: BaseTool, chat_id: str) -> object:
    token = chat_id_var.set(chat_id)
    try:
        return await tool.ainvoke({})
    finally:
        chat_id_var.reset(token)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_a_named_tool_is_answered_from_the_cache_within_one_chat_only(tmp_path: Path) -> None:
    async with _tools(tmp_path, cache_ttl_seconds=60, cacheable_tools=["stamp"]) as tools:
        first = await _call_in_chat(tools["stamp"], "chat-a")
        again = await _call_in_chat(tools["stamp"], "chat-a")
        other_chat = await _call_in_chat(tools["stamp"], "chat-b")

    assert "run-1" in str(first)
    assert again == first
    assert "run-2" in str(other_chat)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_a_tool_that_is_not_named_runs_every_time(tmp_path: Path) -> None:
    async with _tools(tmp_path, cache_ttl_seconds=60, cacheable_tools=["another_tool"]) as tools:
        first = await _call_in_chat(tools["stamp"], "chat-a")
        again = await _call_in_chat(tools["stamp"], "chat-a")

    assert "run-1" in str(first)
    assert "run-2" in str(again)


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize("ttl", [0, None])
async def test_a_named_tool_runs_every_time_without_a_positive_ttl(tmp_path: Path, ttl: int | None) -> None:
    async with _tools(tmp_path, cache_ttl_seconds=ttl, cacheable_tools=["stamp"]) as tools:
        first = await _call_in_chat(tools["stamp"], "chat-a")
        again = await _call_in_chat(tools["stamp"], "chat-a")

    assert "run-1" in str(first)
    assert "run-2" in str(again)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_a_write_after_a_cached_read_makes_the_next_read_run_again(tmp_path: Path) -> None:
    async with _tools(tmp_path, cache_ttl_seconds=60, cacheable_tools=["stamp"]) as tools:
        first = await _call_in_chat(tools["stamp"], "chat-a")
        cached = await _call_in_chat(tools["stamp"], "chat-a")
        await _call_in_chat(tools["bump"], "chat-a")
        after_write = await _call_in_chat(tools["stamp"], "chat-a")

    assert "run-1" in str(first)
    assert cached == first
    assert "run-2" in str(after_write)
