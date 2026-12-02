"""Prompt volume of a routed catalog under each arm, and of an OpenAPI service under the production routing.

[INPUT]
- .arms::Arm, routing_arm (POS: the arm switch of the benchmark process)
- .sources::openapi_tools (POS: tools of an OpenAPI document)
- agent._factory.external_tools::route_external_tools (POS: production routing of MCP servers and OpenAPI services)
- agent._factory.direct_budget::AGGREGATE_DIRECT_TOKEN_BUDGET, SMALL_CONTEXT_WINDOW_TOKENS (POS: the pool of direct schema tokens and the window below which none is direct)
- utils.token_estimation::estimate_tools_schema_tokens (POS: the wire cost of a tool list)
- agent.skills.mcp.core_generator::mcp_skill_generator (POS: the L2 and L3 documents of an MCP skill)
- agent.skills.runtime.skill_catalog_delivery::render_bound_skills_catalog (POS: the L1 catalog block the model reads)
- agent.skills.mcp.tool_name_utils::build_tool_name_map (POS: the function names a skill's tools are called by)

[OUTPUT]
- ArmVolume, RoutedCatalog, measure_arm(): what one arm binds, lists and documents for a set of MCP servers
- OpenApiVolume, measure_openapi(): the schema size of a large OpenAPI service and what production does with it
- listed_and_signed(): how many tools a SKILL.md body lists, and how many it shows with parameters

[POS]
The static cost side of the comparison: tokens that ride on every call (bound schemas, the catalog block) and tokens paid
once a server is selected (its SKILL.md and a tool's own doc). Read through the production routing function and the
production generators, never recomputed, so a change to either shows here as it would in a prompt.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from myrm_agent_harness.agent._factory.direct_budget import AGGREGATE_DIRECT_TOKEN_BUDGET, SMALL_CONTEXT_WINDOW_TOKENS
from myrm_agent_harness.agent._factory.external_tools import route_external_tools
from myrm_agent_harness.agent.skills.mcp.core_generator import mcp_skill_generator
from myrm_agent_harness.agent.skills.mcp.tool_name_utils import build_tool_name_map
from myrm_agent_harness.agent.skills.runtime.skill_catalog_delivery import render_bound_skills_catalog
from myrm_agent_harness.agent.types import AgentRuntimeSpec
from myrm_agent_harness.backends.skills.types import SkillMetadata
from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from myrm_agent_harness.utils.text_utils import get_token_count
from myrm_agent_harness.utils.token_estimation import estimate_tools_schema_tokens
from tests.performance.ptc_bench.arms import Arm, routing_arm
from tests.performance.ptc_bench.sources import openapi_tools

_L3_SAMPLE = 3


@dataclass(frozen=True, slots=True)
class ArmVolume:
    """What one arm puts in front of the model for a set of MCP servers."""

    arm: str
    direct_tools: int
    direct_schema_tokens: int  # bound on every model call
    ptc_servers: int
    l1_tokens: int  # the catalog block that names the PTC servers
    l2_tokens: int  # the SKILL.md bodies of the PTC servers, read once a server is selected
    l2_listed: int  # tools those bodies name
    l2_signed: int  # tools those bodies show with their parameters
    l3_tokens_mean: float  # one tool's own document, mean over the first and last few tools of each server
    per_call_tokens: int  # bound schemas plus the catalog block: what rides on every call before anything is chosen


@dataclass(frozen=True, slots=True)
class RoutedCatalog:
    volume: ArmVolume
    skills: list[SkillMetadata]


@dataclass(frozen=True, slots=True)
class OpenApiVolume:
    operations: int
    tools: int
    direct_schema_tokens: int
    direct_budget: int  # AGGREGATE_DIRECT_TOKEN_BUDGET: what production allows tools bound together
    production_outcome: (
        str  # "direct" when the tools fit the budget, "scripts" when production offers the service to scripts
    )


def listed_and_signed(body: str, functions: Iterable[str]) -> tuple[int, int]:
    """How many of *functions* a SKILL.md body lists as a bullet, and how many of those it shows with a parameter list."""
    listed = signed = 0
    for function in functions:
        name = re.escape(function)
        listed += bool(re.search(rf"^- {name}(?:\(|\s|$)", body, re.MULTILINE))
        signed += bool(re.search(rf"^- {name}\(", body, re.MULTILINE))
    return listed, signed


def _volume_of_skills(
    arm: Arm, direct_schema_tokens: int, direct_tools: int, skills: Sequence[SkillMetadata]
) -> ArmVolume:
    catalog = render_bound_skills_catalog(list(skills))
    l1_tokens = get_token_count(catalog.xml) if catalog else 0
    l2_tokens = listed = signed = 0
    l3: list[int] = []
    for skill in skills:
        assert skill.mcp is not None
        body = mcp_skill_generator.generate_skill_content(skill)
        l2_tokens += get_token_count(body)
        skill_listed, skill_signed = listed_and_signed(body, build_tool_name_map(skill.mcp.tools).values())
        listed += skill_listed
        signed += skill_signed
        sample = [*skill.mcp.tools[:_L3_SAMPLE], *skill.mcp.tools[-_L3_SAMPLE:]]
        l3 += [get_token_count(mcp_skill_generator.generate_tool_doc(skill, name)) for name in sample]
    return ArmVolume(
        arm=arm.value,
        direct_tools=direct_tools,
        direct_schema_tokens=direct_schema_tokens,
        ptc_servers=len(skills),
        l1_tokens=l1_tokens,
        l2_tokens=l2_tokens,
        l2_listed=listed,
        l2_signed=signed,
        l3_tokens_mean=round(sum(l3) / len(l3), 1) if l3 else 0.0,
        per_call_tokens=direct_schema_tokens + l1_tokens,
    )


async def measure_arm(arm: Arm, configs: Sequence[MCPConfig]) -> RoutedCatalog:
    """Route *configs* as *arm* says and read the volume of the outcome."""
    spec = AgentRuntimeSpec(agent_id="ptc-bench", name="ptc-bench", system_prompt="", mcp_servers=list(configs))
    with routing_arm(arm):
        routed = await route_external_tools(spec, script_execution=True, context_window=None)
    volume = _volume_of_skills(
        arm, estimate_tools_schema_tokens(routed.direct_tools), len(routed.direct_tools), routed.skills
    )
    return RoutedCatalog(volume, routed.skills)


async def measure_openapi(operations: int) -> OpenApiVolume:
    tools = await openapi_tools(operations)
    tokens = estimate_tools_schema_tokens(tools)
    return OpenApiVolume(
        operations=operations,
        tools=len(tools),
        direct_schema_tokens=tokens,
        direct_budget=AGGREGATE_DIRECT_TOKEN_BUDGET,
        production_outcome="direct" if tokens <= AGGREGATE_DIRECT_TOKEN_BUDGET else "scripts",
    )


def routing_thresholds() -> dict[str, int]:
    """The two limits production routing applies to every service: the shared pool, and the window that leaves none."""
    return {"pool_tokens": AGGREGATE_DIRECT_TOKEN_BUDGET, "small_window_tokens": SMALL_CONTEXT_WINDOW_TOKENS}
