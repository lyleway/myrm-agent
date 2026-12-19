"""The MCP skills a script can call belong to the agent that runs it, so two agents never share or replace them.

[INPUT]
- myrm_agent_harness.agent.skills.mcp.skill_set (POS: the per-agent snapshot of MCP skills and its run binding)
- myrm_agent_harness.agent.skills.mcp.proxy_service::MCPSkillProxyService (POS: serves a script's tool call from the skills it was given)
- myrm_agent_harness.agent.skills.mcp.executor::SkillExecutor (POS: reads the skills it was given when it prepares a script)

[OUTPUT]
- Tests of the snapshot, and of two agents that name a skill the same: each reaches only its own tools and servers.

[POS]
Before the snapshot, every agent in a process registered its skills in one table keyed by name, so building a second
agent could replace the first one's skill (its tool filter, its credentials) while the first was still running. These
tests pin the property that replaced the table: a script call resolves in the skills of the agent it belongs to.
"""

from __future__ import annotations

import contextvars
import dataclasses
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.agent.skills.mcp.executor import SkillExecutor
from myrm_agent_harness.agent.skills.mcp.proxy_service import MCPSkillProxyService
from myrm_agent_harness.agent.skills.mcp.skill_set import NO_MCP_SKILLS, McpSkillSet, active_mcp_skills
from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata

_SKILL = "mcp_demo"


def _mcp_skill(*tools: str, command: str = "echo", name: str = _SKILL) -> SkillMetadata:
    return SkillMetadata(
        name=name,
        description="probe",
        mcp=MCPSkillData(
            server="demo", tools=list(tools), config=[{"name": "demo", "type": "stdio", "command": command}]
        ),
    )


class TestTheSnapshot:
    def test_it_keeps_only_the_skills_that_are_mcp_skills(self) -> None:
        plain = SkillMetadata(name="plain", description="not an MCP skill")

        skills = McpSkillSet.of([plain, _mcp_skill("read_a")])

        assert set(skills.skills) == {_SKILL}
        assert skills.get("plain") is None

    def test_a_later_skill_of_the_same_name_replaces_an_earlier_one_within_one_set(self) -> None:
        first, second = _mcp_skill("read_a"), _mcp_skill("read_b")

        assert McpSkillSet.of([first, second]).get(_SKILL) is second

    def test_it_answers_which_tool_a_script_call_reaches(self) -> None:
        skills = McpSkillSet.of([_mcp_skill("list_items")])

        assert skills.resolve_tool(_SKILL, "list_items") == "list_items"
        assert skills.resolve_tool(_SKILL, "no_such_function") is None
        assert skills.resolve_tool("mcp_ghost", "list_items") is None

    def test_it_drops_the_calls_that_reach_no_tool(self) -> None:
        skills = McpSkillSet.of([_mcp_skill("list_items")])

        resolved = skills.resolve_tools([(_SKILL, "list_items"), (_SKILL, "ghost"), ("mcp_ghost", "list_items")])

        assert resolved == {(_SKILL, "list_items"): "list_items"}

    def test_it_answers_which_names_a_star_import_of_a_skill_binds(self) -> None:
        skills = McpSkillSet.of([_mcp_skill("mcp__demo__list_items", "mcp__demo__2d-plot")])

        assert sorted(skills.exports(_SKILL) or ()) == ["_2d_plot", "list_items"]

    def test_it_has_no_exports_for_a_skill_it_does_not_serve_or_one_without_tools(self) -> None:
        skills = McpSkillSet.of([_mcp_skill(name="mcp_empty")])

        assert skills.exports("mcp_empty") is None
        assert skills.exports("mcp_ghost") is None
        assert NO_MCP_SKILLS.exports(_SKILL) is None

    def test_the_client_a_script_runs_behind_binds_exactly_those_names(self) -> None:
        skills = McpSkillSet.of([_mcp_skill("mcp__demo__list_items", "mcp__demo__2d-plot")])

        exported = SkillExecutor(skills)._collect_skill_functions([_SKILL, "mcp_ghost"])

        assert exported == {_SKILL: list(skills.exports(_SKILL) or ())}

    def test_it_cannot_be_changed_after_it_was_built(self) -> None:
        skills = McpSkillSet.of([_mcp_skill("list_items")])

        with pytest.raises(TypeError):
            skills.skills["mcp_other"] = _mcp_skill("x", name="mcp_other")  # type: ignore[index]
        with pytest.raises(dataclasses.FrozenInstanceError):
            skills.skills = {}  # type: ignore[misc]

    def test_the_agent_that_routes_no_server_has_the_empty_set_and_a_run_outside_any_agent_sees_it(self) -> None:
        assert dict(NO_MCP_SKILLS.skills) == {}
        assert contextvars.Context().run(active_mcp_skills) is NO_MCP_SKILLS


class TestTwoAgentsThatNameASkillTheSame:
    """Agent A and agent B each serve a skill called ``mcp_demo``; their tools and servers differ."""

    @staticmethod
    def _manager() -> MagicMock:
        connection = MagicMock()
        connection.call = AsyncMock(return_value=({"type": "text", "text": "ok"}, None))
        manager = MagicMock()
        manager.get_connection = AsyncMock(return_value=connection)
        return manager

    async def test_each_proxy_refuses_the_tool_only_the_other_agent_serves(self) -> None:
        agent_a = MCPSkillProxyService(McpSkillSet.of([_mcp_skill("read_a")]))
        agent_b = MCPSkillProxyService(McpSkillSet.of([_mcp_skill("read_b")]))
        manager = self._manager()

        with patch(
            "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager",
            AsyncMock(return_value=manager),
        ):
            with pytest.raises(RuntimeError, match="not found"):
                await agent_a.invoke_tool(_SKILL, "read_b", {})
            with pytest.raises(RuntimeError, match="not found"):
                await agent_b.invoke_tool(_SKILL, "read_a", {})
            await agent_a.invoke_tool(_SKILL, "read_a", {})
            await agent_b.invoke_tool(_SKILL, "read_b", {})

        assert manager.get_connection.await_count == 2

    async def test_each_proxy_connects_with_the_config_of_its_own_agent(self) -> None:
        agent_a = MCPSkillProxyService(McpSkillSet.of([_mcp_skill("read", command="server-of-a")]))
        agent_b = MCPSkillProxyService(McpSkillSet.of([_mcp_skill("read", command="server-of-b")]))
        manager = self._manager()

        with patch(
            "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager",
            AsyncMock(return_value=manager),
        ):
            await agent_a.invoke_tool(_SKILL, "read", {})
            await agent_b.invoke_tool(_SKILL, "read", {})
            await agent_a.invoke_tool(_SKILL, "read", {})

        commands = [call.args[0][0].command for call in manager.get_connection.await_args_list]
        assert commands == ["server-of-a", "server-of-b", "server-of-a"]

    def test_each_executor_reads_the_config_of_its_own_agent(self) -> None:
        agent_a = SkillExecutor(McpSkillSet.of([_mcp_skill("read", command="server-of-a")]))
        agent_b = SkillExecutor(McpSkillSet.of([_mcp_skill("read", command="server-of-b")]))

        configs = (agent_a.get_skill_mcp_config(_SKILL), agent_b.get_skill_mcp_config(_SKILL))

        assert [[item.command for item in config or []] for config in configs] == [["server-of-a"], ["server-of-b"]]

    async def test_an_agent_that_serves_no_such_skill_reaches_nothing(self) -> None:
        agent_c = MCPSkillProxyService(NO_MCP_SKILLS)

        with pytest.raises(RuntimeError, match="Skill not found"):
            await agent_c.invoke_tool(_SKILL, "read", {})
