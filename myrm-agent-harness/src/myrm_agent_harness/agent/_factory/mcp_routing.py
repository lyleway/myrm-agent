"""MCP side of external-tool routing: connect the servers, measure their tools, bind them as tools or scripts.

[INPUT]
- toolkits.mcp.connection_manager::get_mcp_connection_manager (POS: MCP connection pool layer.)
- toolkits.mcp.call_scope::oversized_handler_scope (POS: names the handler that persists the oversized results of this chat's calls on a shared session)
- agent.skills.mcp.core_generator::mcp_skill_generator (POS: PTC skill metadata generator)
- toolkits.mcp.annotations::judge_tools (POS: the one place a server's self-reported hints turn into host behavior)
- core.security.tool_registry::McpToolSafety (POS: the safety records of the MCP tools an agent routed)

[OUTPUT]
- ConnectedMcpServer, McpDiscovery: the connected servers with what their schemas cost, and the safety record of every tool
- discover_mcp_servers(): connect the servers, measure them, and judge the safety of every tool they offer
- direct_mcp_tools(): the servers' tools as Turn1 function-calling tools, sharing the MCP result cache
- mcp_script_skills(): the servers as PTC skills

[POS]
The MCP half of ``external_tools.route_external_tools``. It knows how to reach servers and how to offer them, not which
way each one goes: that is decided once for MCP servers and OpenAPI services together (``direct_budget``), so a server
does not route differently because of the kind of its neighbours.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from langchain_core.tools import BaseTool

from myrm_agent_harness.agent.skills.mcp.cache_policy import (
    cache_config_from_values,
    get_cache_buckets,
    is_explicitly_cacheable_config,
    make_cache_key,
    resolve_cache_ttl_from_config,
)
from myrm_agent_harness.core.context_vars import chat_id_var
from myrm_agent_harness.core.security.tool_registry import (
    NO_MCP_TOOL_SAFETY,
    MCPAnnotations,
    McpToolSafety,
    SafetyMetadata,
)
from myrm_agent_harness.toolkits.mcp.annotations import judge_tools
from myrm_agent_harness.toolkits.mcp.call_scope import oversized_handler_scope
from myrm_agent_harness.toolkits.mcp.config import (
    MCPConfig,
    mcp_config_to_runtime_dict,
)
from myrm_agent_harness.toolkits.mcp.structured_tool import SafeStructuredTool
from myrm_agent_harness.utils.token_estimation import estimate_tools_schema_tokens

if TYPE_CHECKING:
    from myrm_agent_harness.agent.skills import SkillMetadata
    from myrm_agent_harness.toolkits.mcp.client import MCPServerConfigProtocol

logger = logging.getLogger(__name__)


def _config_to_dict(cfg: MCPServerConfigProtocol) -> dict[str, object]:
    """Convert MCPServerConfigProtocol to runtime dict preserving all fields."""
    return mcp_config_to_runtime_dict(cfg)


@dataclass(frozen=True, slots=True)
class ConnectedMcpServer:
    """A server that connected and offers tools, with what the schemas of those tools cost in a request."""

    config: MCPConfig
    tools: tuple[BaseTool, ...]
    schema_tokens: int


@dataclass(frozen=True, slots=True)
class McpDiscovery:
    """The servers that connected, and the safety record of every tool they offer."""

    servers: list[ConnectedMcpServer]
    safety: McpToolSafety = NO_MCP_TOOL_SAFETY
    """Judged from each server's own config for every tool it offers, whichever way the tool is later offered."""


def _wrap_direct_tool_with_cache(tool: BaseTool, cfg: MCPConfig) -> BaseTool:
    """Give Direct FC tools the same result cache as PTC without changing routing.

    Only an explicitly cacheable tool is served from the cache, and every other call clears it: a write must
    never leave a stale read behind, and a server's own statement that a tool only reads cannot be checked.
    """
    if not isinstance(tool, BaseTool):
        return tool
    metadata = getattr(tool, "metadata", {}) or {}
    if not isinstance(metadata, dict):
        metadata = {}
    policy = cache_config_from_values(
        getattr(cfg, "cache_ttl_seconds", None),
        getattr(cfg, "cacheable_tools", None),
    )

    async def invoke(params: dict[str, object]) -> object:
        # The shared session holds no handler: this chat's own persists the oversized results of its calls.
        with oversized_handler_scope(getattr(cfg, "oversized_result_handler", None)):
            return await tool.ainvoke(params)

    async def cached_call(**params: object) -> object:
        session_id = chat_id_var.get().strip()
        if not session_id:
            # Never share a Direct FC cache bucket without a session key; a
            # missing context would otherwise become cross-session state.
            return await invoke(params)
        cache_ttl = resolve_cache_ttl_from_config(policy, tool.name)
        cache_key = make_cache_key(session_id, cfg.name, tool.name, params) if cache_ttl is not None else None
        if cache_key is not None and cache_ttl is not None:
            cached = get_cache_buckets().get(cache_ttl).get(cache_key)
            if cached is not None:
                logger.debug("MCP Direct FC cache hit: %s.%s", cfg.name, tool.name)
                return cached

        result = await invoke(params)
        if cache_key is not None and cache_ttl is not None:
            get_cache_buckets().get(cache_ttl).set(cache_key, result)
        elif not is_explicitly_cacheable_config(policy, tool.name):
            get_cache_buckets().clear()
        return result

    return SafeStructuredTool(
        name=tool.name,
        description=tool.description,
        args_schema=tool.args_schema or {"type": "object", "properties": {}},
        coroutine=cached_call,
        response_format="content",
        metadata=metadata,
    )


async def discover_mcp_servers(mcp_servers: Sequence[MCPServerConfigProtocol]) -> McpDiscovery:
    """Connect *mcp_servers*, measure what their tools cost, and judge the safety of every tool.

    A server that fails to connect or offers no tool is skipped with a warning. One whose latest start failed after
    taking its connect limit is not started again while this call waits: a background probe retries it, and it joins
    the first call after the probe succeeds.
    """
    from myrm_agent_harness.toolkits.mcp.connection_manager import (
        get_mcp_connection_manager,
    )

    servers: list[ConnectedMcpServer] = []
    safety_records: dict[str, tuple[SafetyMetadata, MCPAnnotations]] = {}

    all_mcp_configs = cast("list[MCPConfig]", list(mcp_servers))
    manager = await get_mcp_connection_manager()

    conn_results = await asyncio.gather(
        *(manager.get_connection([cfg], defer_slow_failures=True) for cfg in all_mcp_configs),
        return_exceptions=True,
    )

    for cfg, conn in zip(all_mcp_configs, conn_results, strict=True):
        if isinstance(conn, BaseException):
            logger.warning("MCP server '%s' failed to connect, skipping: %s", cfg.name, conn)
            continue

        server_tools = conn.tools_by_server.get(cfg.name) or next(
            (tools for tools in conn.tools_by_server.values() if tools), []
        )
        if not server_tools:
            logger.warning("MCP server '%s' exposed no tools, skipping", cfg.name)
            continue

        safety_records.update(judge_tools(server_tools, host_serial=getattr(cfg, "host_serial", False)))
        schema_tokens = estimate_tools_schema_tokens(server_tools)
        servers.append(ConnectedMcpServer(config=cfg, tools=tuple(server_tools), schema_tokens=schema_tokens))
        logger.info("MCP server '%s': %d tools, ~%d schema tokens", cfg.name, len(server_tools), schema_tokens)

    return McpDiscovery(servers=servers, safety=McpToolSafety.of(safety_records))


def direct_mcp_tools(servers: Sequence[ConnectedMcpServer]) -> list[BaseTool]:
    """The tools of *servers* as Turn1 function-calling tools."""
    return [_wrap_direct_tool_with_cache(tool, server.config) for server in servers for tool in server.tools]


async def mcp_script_skills(servers: Sequence[ConnectedMcpServer]) -> list[SkillMetadata]:
    """*servers* as PTC skills: the model calls their tools from scripts."""
    from myrm_agent_harness.agent.skills.mcp.core_generator import mcp_skill_generator

    if not servers:
        return []

    configs = [server.config for server in servers]
    logger.info("MCP PTC skill generation: %d server(s): %s", len(configs), [cfg.name for cfg in configs])
    skills = await mcp_skill_generator.generate_metadata_only(configs)
    logger.info("MCP PTC skill generation: produced %d skill(s)", len(skills))

    for skill in skills:
        if skill.mcp:
            owned = [cfg for cfg in configs if cfg.name == skill.mcp.server]
            skill.mcp.config = [_config_to_dict(cfg) for cfg in (owned or configs)]
    return skills
