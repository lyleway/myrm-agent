"""Drive the external-tool routing the way the agent assembly does, over stand-in MCP servers and OpenAPI services.

[INPUT]
- agent._factory.external_tools::ExternalTools, route_external_tools (POS: the one routing of MCP servers and OpenAPI services)
- agent._factory.mcp_routing::ConnectedMcpServer, McpDiscovery (POS: the connected MCP servers with what their schemas cost)
- tests.support.openapi_services::bridge_of, raw_config (POS: OpenAPI services of a chosen size behind a stand-in bridge)

[OUTPUT]
- mcp_server: a connected server whose schemas cost a stated number of tokens
- mcp_skill: the PTC skill a server becomes
- spec_of: an agent spec naming MCP servers (by name or by config) and OpenAPI services
- connected_pool: a connection pool that answers each named server with its tools and refuses every other
- route: one routing of a spec; the routed tools, the discovery spy and the bridge spy

[POS]
Pytest-only support: discovery and the skill generator are replaced (no process is spawned), the budget, the demotion
and the refusal rules run unchanged, so a routing test states the sizes it is about and not how a server is connected.
``connected_pool`` goes one step lower: discovery itself runs, over a pool that holds the given tools.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.tools import BaseTool

from myrm_agent_harness.agent._factory.external_tools import ExternalTools, route_external_tools
from myrm_agent_harness.agent._factory.mcp_routing import ConnectedMcpServer, McpDiscovery
from myrm_agent_harness.agent.types import AgentRuntimeSpec
from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata
from myrm_agent_harness.core.security.tool_registry import NO_MCP_TOOL_SAFETY, McpToolSafety
from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from myrm_agent_harness.toolkits.openapi_bridge import OpenAPIService
from tests.support.openapi_services import bridge_of, raw_config

_BRIDGE = "myrm_agent_harness.toolkits.openapi_bridge.OpenAPIBridge"
_POOL = "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager"
_DISCOVER = "myrm_agent_harness.agent._factory.external_tools.discover_mcp_servers"
_SKILLS = "myrm_agent_harness.agent._factory.external_tools.mcp_script_skills"


def mcp_server(name: str, tokens: int) -> ConnectedMcpServer:
    """A connected server with one tool, ``mcp__{name}__read``, whose schemas cost *tokens*."""
    tool = MagicMock()
    tool.name = f"mcp__{name}__read"
    return ConnectedMcpServer(
        config=MCPConfig(name=name, type="stdio", command="echo"), tools=(tool,), schema_tokens=tokens
    )


def mcp_skill(server: str) -> SkillMetadata:
    return SkillMetadata(
        name=f"mcp_{server}_skill",
        description="probe",
        mcp=MCPSkillData(server=server, tools=[f"mcp__{server}__read"], config=[{"name": server, "type": "stdio"}]),
    )


@contextmanager
def connected_pool(tools_by_server: Mapping[str, Sequence[BaseTool]]) -> Iterator[MagicMock]:
    """The MCP connection pool answers each named server with its tools; any other server refuses the connection."""

    async def get_connection(configs: list[MCPConfig], *, defer_slow_failures: bool = False) -> SimpleNamespace:
        (config,) = configs
        if config.name not in tools_by_server:
            raise RuntimeError("connection refused")
        return SimpleNamespace(tools_by_server={config.name: list(tools_by_server[config.name])})

    manager = MagicMock()
    manager.get_connection = AsyncMock(side_effect=get_connection)
    with patch(_POOL, AsyncMock(return_value=manager)):
        yield manager


def spec_of(*, mcp: Sequence[str | MCPConfig] = (), openapi: Sequence[str] = ()) -> AgentRuntimeSpec:
    """A spec naming MCP servers (a name, or a config a test built) and OpenAPI services."""
    return AgentRuntimeSpec(
        agent_id="agent",
        name="agent",
        system_prompt="test",
        mcp_servers=[
            server if isinstance(server, MCPConfig) else MCPConfig(name=server, type="stdio", command="echo")
            for server in mcp
        ],
        openapi_services=[raw_config(name) for name in openapi],
    )


async def route(
    spec: AgentRuntimeSpec,
    *,
    script_execution: bool = True,
    context_window: int | None = None,
    mcp: Sequence[ConnectedMcpServer] = (),
    safety: McpToolSafety = NO_MCP_TOOL_SAFETY,
    openapi: Mapping[str, OpenAPIService | Exception] | None = None,
) -> tuple[ExternalTools, AsyncMock, MagicMock]:
    """Route *spec* over the given connected servers and loadable services.

    Returns the routed tools, the spy on MCP discovery and the spy on the OpenAPI bridge class.
    """
    discover = AsyncMock(return_value=McpDiscovery(servers=list(mcp), safety=safety))
    skills = AsyncMock(side_effect=lambda servers: [mcp_skill(server.config.name) for server in servers])
    with (
        patch(_DISCOVER, new=discover),
        patch(_SKILLS, new=skills),
        patch(_BRIDGE, return_value=bridge_of(openapi or {})) as bridge,
    ):
        routed = await route_external_tools(spec, script_execution=script_execution, context_window=context_window)
    return routed, discover, bridge
