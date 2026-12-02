"""External tool routing: the MCP servers and OpenAPI services of an agent, each bound as tools or offered to scripts.

[INPUT]
- agent._factory.direct_budget::direct_budget, demote_over_budget (POS: the Turn1 schema budget all external services share)
- agent._factory.mcp_routing::McpDiscovery, direct_mcp_tools, discover_mcp_servers, mcp_script_skills (POS: the MCP half of the routing)
- agent._factory.openapi_routing::load_openapi_services (POS: the OpenAPI half of the routing)
- agent.skills.mcp.openapi_skill::build_openapi_skills (POS: the script skills of OpenAPI services)
- agent.config.exceptions::ConfigIncompleteError (POS: the user-facing error of an agent configuration that cannot work)
- core.security.ocap::CapabilityAction, check_capability_access (POS: the signed capability a delegated agent runs under)
- core.security.tool_registry::NO_MCP_TOOL_SAFETY, McpToolSafety (POS: the safety records of the MCP tools an agent routed)

[OUTPUT]
- ExternalTools: the direct tools, the script skills and the MCP safety records of one agent's external services
- route_external_tools(): measure both kinds of service against one budget; skills no script can call are refused, or left out of a delegated child that may not execute code

[POS]
The one place SkillAgent assembly learns what an agent reaches outside the host. Every service is measured against one
pool whose size follows the agent's context window, and the largest that do not fit are offered to scripts instead of
bound as tools. A skill is called from a script, so an agent that cannot run scripts must not be handed one. When its
own configuration turns scripts off, the assembly stops with a ``ConfigIncompleteError`` the user can act on instead of
building an agent whose catalog lists functions it can never call. A delegated child whose capability withholds
EXECUTE cannot be fixed by any setting of its own and still has its other tools, so the skills are left out and the
child is built without them.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from myrm_agent_harness.agent._factory.direct_budget import demote_over_budget, direct_budget
from myrm_agent_harness.agent._factory.mcp_routing import (
    McpDiscovery,
    direct_mcp_tools,
    discover_mcp_servers,
    mcp_script_skills,
)
from myrm_agent_harness.agent._factory.openapi_routing import load_openapi_services
from myrm_agent_harness.agent.config.exceptions import ConfigIncompleteError
from myrm_agent_harness.agent.skills.mcp.openapi_skill import build_openapi_skills
from myrm_agent_harness.core.security.ocap import CapabilityAction, check_capability_access
from myrm_agent_harness.core.security.tool_registry import NO_MCP_TOOL_SAFETY, McpToolSafety

if TYPE_CHECKING:
    from langchain_core.tools import BaseTool

    from myrm_agent_harness.agent.types import AgentRuntimeSpec
    from myrm_agent_harness.backends.skills.types import SkillMetadata

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ExternalTools:
    """What an agent reaches outside the host."""

    direct_tools: list[BaseTool]
    skills: list[SkillMetadata]
    safety: McpToolSafety = NO_MCP_TOOL_SAFETY
    """The safety record of every MCP tool the agent's servers offer, direct and script alike."""


async def route_external_tools(
    spec: AgentRuntimeSpec, *, script_execution: bool, context_window: int | None
) -> ExternalTools:
    """Route the MCP servers and OpenAPI services of *spec*.

    Args:
        spec: the agent's runtime spec
        script_execution: whether the agent has a tool that runs scripts
        context_window: the context window of the agent's model in tokens, None when unknown

    Raises:
        ConfigIncompleteError: a service has to be called from a script but the agent's configuration cannot run
            one, or the OpenAPI services produced no endpoint
    """
    mcp = await discover_mcp_servers(spec.mcp_servers) if spec.mcp_servers else McpDiscovery(servers=[])
    apis = await load_openapi_services(spec.openapi_services) if spec.openapi_services else []

    may_execute = check_capability_access(CapabilityAction.EXECUTE)
    budget = direct_budget(context_window, scripts_available=script_execution and may_execute)
    sizes = [*(server.schema_tokens for server in mcp.servers), *(api.direct_schema_tokens() for api in apis)]
    demoted = demote_over_budget(sizes, budget)
    direct_servers, script_servers = _split(mcp.servers, demoted, first=0)
    direct_apis, script_apis = _split(apis, demoted, first=len(mcp.servers))

    mcp_skills = await mcp_script_skills(script_servers)
    claimed = {skill.name: skill.mcp.server for skill in mcp_skills if skill.mcp is not None}
    skills = [*mcp_skills, *build_openapi_skills(script_apis, claimed)]
    direct_tools = [*(tool for api in direct_apis for tool in api.direct_tools()), *direct_mcp_tools(direct_servers)]
    logger.info(
        "External routing: budget %d tokens (window %s), %d direct tool(s), %d service(s) offered to scripts: %s",
        budget,
        context_window,
        len(direct_tools),
        len(script_servers) + len(script_apis),
        [*(server.config.name for server in script_servers), *(api.name for api in script_apis)],
    )

    if skills and not may_execute:
        skills = _left_out(skills)
    elif skills and not script_execution:
        raise _script_execution_required(skills)
    return ExternalTools(direct_tools=direct_tools, skills=skills, safety=mcp.safety)


def _split[T](services: Sequence[T], demoted: set[int], *, first: int) -> tuple[list[T], list[T]]:
    """*services* as (bound as tools, offered to scripts); *first* is the position of the first in the pool."""
    direct = [service for position, service in enumerate(services, start=first) if position not in demoted]
    scripts = [service for position, service in enumerate(services, start=first) if position in demoted]
    return direct, scripts


def _server_names(skills: list[SkillMetadata]) -> list[str]:
    return sorted(skill.mcp.server for skill in skills if skill.mcp is not None)


def _left_out(skills: list[SkillMetadata]) -> list[SkillMetadata]:
    """No skills: the capability this agent runs under cannot execute code, so none of them could be called."""
    logger.warning(
        "Leaving out %d external service(s) only a script can call: the capability this agent runs under "
        "cannot execute code: %s",
        len(skills),
        _server_names(skills),
    )
    return []


def _script_execution_required(skills: list[SkillMetadata]) -> ConfigIncompleteError:
    names = _server_names(skills)
    return ConfigIncompleteError(
        user_friendly_message={
            "en": (
                "Some connected tools can only be used through code execution, "
                "which is turned off for this agent. Turn it on, or remove those tools in the agent settings."
            ),
            "zh": "部分已连接的工具需要通过代码执行来调用，但当前智能体已关闭代码执行。请开启代码执行，或在智能体设置中移除这些工具。",
        },
        technical_details=f"{len(names)} external service(s) are offered to scripts while script execution is off: {names}",
        resolution_steps=[
            "Turn on code execution (shell tools) for this agent",
            "Or open Agent settings and remove the listed MCP servers / OpenAPI services",
            "Save the agent and retry",
        ],
        error_code="external_tools_require_shell",
    )
