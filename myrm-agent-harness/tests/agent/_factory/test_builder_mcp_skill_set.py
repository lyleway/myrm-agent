"""The agent the builder assembles carries exactly the MCP skills and tool records its own routing produced."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.agent._factory.builder import create_skill_agent
from myrm_agent_harness.agent._factory.mcp_routing import McpDiscovery
from myrm_agent_harness.agent.skills.mcp.skill_set import McpSkillSet
from myrm_agent_harness.agent.types import AgentRuntimeSpec
from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata
from myrm_agent_harness.core.security.tool_registry import NO_MCP_TOOL_SAFETY, McpToolSafety, SafetyMetadata
from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from tests.support.external_routing import mcp_server

_DISCOVER = "myrm_agent_harness.agent._factory.external_tools.discover_mcp_servers"
_SKILLS = "myrm_agent_harness.agent._factory.external_tools.mcp_script_skills"
_TOO_LARGE_FOR_THE_POOL = 1_000_000


def _mcp_skill(name: str, tool: str) -> SkillMetadata:
    return SkillMetadata(
        name=name,
        description="probe",
        mcp=MCPSkillData(server=name, tools=[tool], config=[{"name": name, "type": "stdio", "command": "echo"}]),
    )


async def _build_agent(
    spec: AgentRuntimeSpec,
    *,
    skills: Sequence[SkillMetadata] = (),
    safety: McpToolSafety = NO_MCP_TOOL_SAFETY,
) -> tuple[Mapping[str, object], AsyncMock]:
    """Build an agent whose servers all go to scripts, which yield *skills*; return what the builder passed the agent
    and the discovery mock."""
    servers = [mcp_server(config.name, _TOO_LARGE_FOR_THE_POOL) for config in spec.mcp_servers]
    discover = AsyncMock(return_value=McpDiscovery(servers=servers, safety=safety))
    with (
        patch(_DISCOVER, new=discover),
        patch(_SKILLS, new=AsyncMock(return_value=list(skills))),
        patch("myrm_agent_harness.agent.skill_agent.SkillAgent") as agent_class,
    ):
        await create_skill_agent(spec=spec, llm=MagicMock(), executor=MagicMock())
    return agent_class.call_args.kwargs, discover


async def _build(spec: AgentRuntimeSpec, *, skills: Sequence[SkillMetadata] = ()) -> tuple[McpSkillSet, AsyncMock]:
    kwargs, discover = await _build_agent(spec, skills=skills)
    mcp_skills = kwargs["mcp_skills"]
    assert isinstance(mcp_skills, McpSkillSet)
    return mcp_skills, discover


async def _build_safety(spec: AgentRuntimeSpec, safety: McpToolSafety = NO_MCP_TOOL_SAFETY) -> McpToolSafety:
    kwargs, _ = await _build_agent(spec, safety=safety)
    built = kwargs["mcp_tool_safety"]
    assert isinstance(built, McpToolSafety)
    return built


def _spec(agent_id: str, *servers: str) -> AgentRuntimeSpec:
    return AgentRuntimeSpec(
        agent_id=agent_id,
        name=agent_id,
        system_prompt="test",
        mcp_servers=[MCPConfig(name=server, type="stdio", command="echo") for server in servers],
    )


@pytest.mark.asyncio
async def test_an_agent_without_mcp_servers_carries_no_skills_and_routes_nothing() -> None:
    skills, discover = await _build(_spec("agent-no-mcp"))

    assert dict(skills.skills) == {}
    discover.assert_not_called()


@pytest.mark.asyncio
async def test_an_agent_carries_the_skills_its_own_routing_produced() -> None:
    skills, discover = await _build(_spec("agent-a", "a"), skills=[_mcp_skill("mcp_a", "read_a")])

    assert set(skills.skills) == {"mcp_a"}
    assert skills.resolve_tool("mcp_a", "read_a") == "read_a"
    discover.assert_awaited_once()


@pytest.mark.asyncio
async def test_building_another_agent_leaves_the_skills_of_the_first_untouched() -> None:
    first, _ = await _build(_spec("agent-a", "a"), skills=[_mcp_skill("mcp_a", "read_a")])
    second, _ = await _build(_spec("agent-b", "b"), skills=[_mcp_skill("mcp_b", "read_b")])

    assert set(first.skills) == {"mcp_a"}
    assert set(second.skills) == {"mcp_b"}
    assert first.get("mcp_b") is None
    assert second.get("mcp_a") is None


@pytest.mark.asyncio
async def test_an_agent_carries_the_tool_records_its_own_routing_judged() -> None:
    record = (SafetyMetadata(is_concurrent_safe=True), {})

    safety = await _build_safety(_spec("agent-a", "a"), McpToolSafety.of({"mcp__a__read": record}))

    assert safety.get("mcp__a__read") == record


@pytest.mark.asyncio
async def test_an_agent_without_mcp_servers_carries_no_tool_records() -> None:
    safety = await _build_safety(_spec("agent-no-mcp"))

    assert safety is NO_MCP_TOOL_SAFETY


@pytest.mark.asyncio
async def test_building_another_agent_leaves_the_tool_records_of_the_first_untouched() -> None:
    first = await _build_safety(
        _spec("agent-a", "a"), McpToolSafety.of({"mcp__x__act": (SafetyMetadata(is_destructive=True), {})})
    )
    second = await _build_safety(
        _spec("agent-b", "b"), McpToolSafety.of({"mcp__x__act": (SafetyMetadata(is_concurrent_safe=True), {})})
    )

    first_record = first.get("mcp__x__act")
    second_record = second.get("mcp__x__act")
    assert first_record is not None
    assert second_record is not None
    assert (first_record[0].is_destructive, first_record[0].is_concurrent_safe) == (True, False)
    assert (second_record[0].is_destructive, second_record[0].is_concurrent_safe) == (False, True)
