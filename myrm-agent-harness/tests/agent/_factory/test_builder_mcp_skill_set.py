"""The agent the builder assembles carries exactly the MCP skills and tool records its own routing produced."""

from __future__ import annotations

from collections.abc import Mapping
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.agent._factory.builder import create_skill_agent
from myrm_agent_harness.agent._factory.mcp_routing import MCPRoutingResult
from myrm_agent_harness.agent.skills.mcp.skill_set import McpSkillSet
from myrm_agent_harness.agent.types import AgentRuntimeSpec
from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata
from myrm_agent_harness.core.security.tool_registry import NO_MCP_TOOL_SAFETY, McpToolSafety, SafetyMetadata
from myrm_agent_harness.toolkits.mcp.config import MCPConfig


def _mcp_skill(name: str, tool: str) -> SkillMetadata:
    return SkillMetadata(
        name=name,
        description="probe",
        mcp=MCPSkillData(server=name, tools=[tool], config=[{"name": name, "type": "stdio", "command": "echo"}]),
    )


async def _build_agent(spec: AgentRuntimeSpec, routed: MCPRoutingResult) -> tuple[Mapping[str, object], AsyncMock]:
    """Build an agent whose routing yields ``routed``; return what the builder passed the agent, and the routing mock."""
    route = AsyncMock(return_value=routed)
    with (
        patch("myrm_agent_harness.agent._factory.builder.route_mcp_servers", new=route),
        patch("myrm_agent_harness.agent.skill_agent.SkillAgent") as agent_class,
    ):
        await create_skill_agent(spec=spec, llm=MagicMock(), executor=MagicMock())
    return agent_class.call_args.kwargs, route


async def _build(spec: AgentRuntimeSpec, routed: MCPRoutingResult) -> tuple[McpSkillSet, AsyncMock]:
    kwargs, route = await _build_agent(spec, routed)
    skills = kwargs["mcp_skills"]
    assert isinstance(skills, McpSkillSet)
    return skills, route


async def _build_safety(spec: AgentRuntimeSpec, routed: MCPRoutingResult) -> McpToolSafety:
    kwargs, _ = await _build_agent(spec, routed)
    safety = kwargs["mcp_tool_safety"]
    assert isinstance(safety, McpToolSafety)
    return safety


def _spec(agent_id: str, *servers: str) -> AgentRuntimeSpec:
    return AgentRuntimeSpec(
        agent_id=agent_id,
        name=agent_id,
        system_prompt="test",
        mcp_servers=[MCPConfig(name=server, type="stdio", command="echo") for server in servers],
    )


@pytest.mark.asyncio
async def test_an_agent_without_mcp_servers_carries_no_skills_and_routes_nothing() -> None:
    skills, route = await _build(_spec("agent-no-mcp"), MCPRoutingResult(skills=[], direct_tools=[]))

    assert dict(skills.skills) == {}
    route.assert_not_called()


@pytest.mark.asyncio
async def test_an_agent_carries_the_skills_its_own_routing_produced() -> None:
    routed = MCPRoutingResult(skills=[_mcp_skill("mcp_a", "read_a")], direct_tools=[])

    skills, route = await _build(_spec("agent-a", "a"), routed)

    assert set(skills.skills) == {"mcp_a"}
    assert skills.resolve_tool("mcp_a", "read_a") == "read_a"
    route.assert_awaited_once()


@pytest.mark.asyncio
async def test_building_another_agent_leaves_the_skills_of_the_first_untouched() -> None:
    first, _ = await _build(
        _spec("agent-a", "a"), MCPRoutingResult(skills=[_mcp_skill("mcp_a", "read_a")], direct_tools=[])
    )
    second, _ = await _build(
        _spec("agent-b", "b"), MCPRoutingResult(skills=[_mcp_skill("mcp_b", "read_b")], direct_tools=[])
    )

    assert set(first.skills) == {"mcp_a"}
    assert set(second.skills) == {"mcp_b"}
    assert first.get("mcp_b") is None
    assert second.get("mcp_a") is None


@pytest.mark.asyncio
async def test_an_agent_carries_the_tool_records_its_own_routing_judged() -> None:
    record = (SafetyMetadata(is_concurrent_safe=True), {})
    routed = MCPRoutingResult(skills=[], direct_tools=[], safety=McpToolSafety.of({"mcp__a__read": record}))

    safety = await _build_safety(_spec("agent-a", "a"), routed)

    assert safety.get("mcp__a__read") == record


@pytest.mark.asyncio
async def test_an_agent_without_mcp_servers_carries_no_tool_records() -> None:
    safety = await _build_safety(_spec("agent-no-mcp"), MCPRoutingResult(skills=[], direct_tools=[]))

    assert safety is NO_MCP_TOOL_SAFETY


@pytest.mark.asyncio
async def test_building_another_agent_leaves_the_tool_records_of_the_first_untouched() -> None:
    first = await _build_safety(
        _spec("agent-a", "a"),
        MCPRoutingResult(
            skills=[],
            direct_tools=[],
            safety=McpToolSafety.of({"mcp__x__act": (SafetyMetadata(is_destructive=True), {})}),
        ),
    )
    second = await _build_safety(
        _spec("agent-b", "b"),
        MCPRoutingResult(
            skills=[],
            direct_tools=[],
            safety=McpToolSafety.of({"mcp__x__act": (SafetyMetadata(is_concurrent_safe=True), {})}),
        ),
    )

    first_record = first.get("mcp__x__act")
    second_record = second.get("mcp__x__act")
    assert first_record is not None
    assert second_record is not None
    assert (first_record[0].is_destructive, first_record[0].is_concurrent_safe) == (True, False)
    assert (second_record[0].is_destructive, second_record[0].is_concurrent_safe) == (False, True)
