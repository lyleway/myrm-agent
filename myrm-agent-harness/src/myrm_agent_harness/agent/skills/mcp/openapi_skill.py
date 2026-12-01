"""Script skills of OpenAPI services.

[INPUT]
- agent.skills.mcp.core_generator::mcp_skill_generator (POS: names, documents and builds the skill of a service)
- backends.skills.types::SkillMetadata (POS: skill metadata: frontmatter fields plus load-time computed state)
- toolkits.mcp.config::mcp_tool_name (POS: the ``mcp__{server}__{tool}`` name every gate of a script call reads)
- toolkits.openapi_bridge::OpenAPIService (POS: the endpoints of one service behind one executor)

[OUTPUT]
- build_openapi_skills: one script skill per OpenAPI service, each function calling one endpoint

[POS]
A service whose schema is too large to bind as direct tools is offered to scripts instead: the same skill a MCP server
becomes, whose functions the host itself answers. Its functions carry the ``mcp__{service}__{operation}`` names of an
MCP tool, so the gates that judge a script's calls by name (spend, approval, scope) read both kinds alike. The skill
holds the service's ``call`` as its invoker and the longest one call may take as the run-time limit of its config, so
the script runtime sizes and bounds it like any MCP server.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import replace

from myrm_agent_harness.agent.skills.mcp.core_generator import mcp_skill_generator
from myrm_agent_harness.backends.skills.types import SkillMetadata, ToolInvoker
from myrm_agent_harness.toolkits.mcp.config import mcp_tool_name
from myrm_agent_harness.toolkits.openapi_bridge import EndpointTool, OpenAPIService

logger = logging.getLogger(__name__)


def build_openapi_skills(services: Sequence[OpenAPIService], claimed: Mapping[str, str]) -> list[SkillMetadata]:
    """One skill per service; *claimed* maps the skill names already taken (by MCP servers) to their owners."""
    taken = dict(claimed)
    skills: list[SkillMetadata] = []
    for service in services:
        functions, operations = _named_functions(service)
        skill = mcp_skill_generator.create_skill_metadata(
            service.name,
            functions,
            service.description,
            skill_name=mcp_skill_generator.claim_skill_name(service.name, taken),
            kind="OpenAPI",
            config=[{"name": service.name, "type": "openapi", "execute_timeout": service.call_budget_seconds}],
            invoker=_invoker(service, operations),
        )
        taken[skill.name] = service.name
        skills.append(skill)
    return skills


def _named_functions(service: OpenAPIService) -> tuple[list[EndpointTool], dict[str, str]]:
    """The service's endpoints under their script names, and the operation each script name calls.

    Two operations that fold to one name keep the first: the later one could not be told apart by the script.
    """
    functions: list[EndpointTool] = []
    operations: dict[str, str] = {}
    for endpoint in service.script_descriptions():
        name = mcp_tool_name(service.name, endpoint.name)
        if name in operations:
            logger.warning(
                "OpenAPI service '%s': operations '%s' and '%s' share the script name '%s'; the latter is left out",
                service.name,
                operations[name],
                endpoint.name,
                name,
            )
            continue
        operations[name] = endpoint.name
        functions.append(replace(endpoint, name=name))
    return functions, operations


def _invoker(service: OpenAPIService, operations: Mapping[str, str]) -> ToolInvoker:
    async def invoke(tool_name: str, arguments: Mapping[str, object]) -> object:
        return await service.call(operations[tool_name], arguments)

    return invoke
