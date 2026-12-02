"""The agent the builder assembles reaches each OpenAPI service the way its size and the agent's means allow, and an
enabled service that does not load stops the assembly."""

from __future__ import annotations

from collections.abc import Mapping
from unittest.mock import MagicMock, patch

import pytest

from myrm_agent_harness.agent._factory.builder import create_skill_agent
from myrm_agent_harness.agent.config.exceptions import ConfigIncompleteError
from myrm_agent_harness.agent.skills.mcp.skill_set import McpSkillSet
from myrm_agent_harness.agent.types import AgentRuntimeSpec
from myrm_agent_harness.backends.skills import InMemorySkillBackend
from myrm_agent_harness.toolkits.openapi_bridge import OpenAPIService
from tests.support.openapi_services import bridge_of, endpoints_to_exceed_budget, raw_config, service

_BRIDGE = "myrm_agent_harness.toolkits.openapi_bridge.OpenAPIBridge"


async def _build(
    outcomes: Mapping[str, OpenAPIService | Exception],
    *,
    disabled: tuple[str, ...] = (),
    no_builtin_tools: bool = False,
    enable_shell_tools: bool = True,
) -> tuple[Mapping[str, object], MagicMock]:
    """What the builder hands the agent when the services in *outcomes* load (or fail) as given, and the bridge used."""
    bridge = bridge_of(outcomes)
    spec = AgentRuntimeSpec(
        agent_id="agent-openapi",
        name="agent-openapi",
        system_prompt="test",
        openapi_services=[
            *(raw_config(name) for name in outcomes),
            *(raw_config(name, enabled=False) for name in disabled),
        ],
        no_builtin_tools=no_builtin_tools,
    )
    with patch(_BRIDGE, return_value=bridge), patch("myrm_agent_harness.agent.skill_agent.SkillAgent") as agent_class:
        await create_skill_agent(
            spec=spec, llm=MagicMock(), executor=MagicMock(), enable_shell_tools=enable_shell_tools
        )
    return agent_class.call_args.kwargs, bridge


def _tool_names(built: Mapping[str, object]) -> list[str]:
    tools = built["tools"]
    assert isinstance(tools, list)
    return [tool.name for tool in tools]


def _skills(built: Mapping[str, object]) -> McpSkillSet:
    skills = built["mcp_skills"]
    assert isinstance(skills, McpSkillSet)
    return skills


class TestAServiceThatFitsTheBudget:
    @pytest.mark.parametrize("enable_shell_tools", [True, False])
    async def test_it_is_bound_as_tools_whatever_the_agent_can_run(self, enable_shell_tools: bool):
        built, _ = await _build({"svc": service("svc", 3)}, enable_shell_tools=enable_shell_tools)

        assert _tool_names(built) == ["svc_op0", "svc_op1", "svc_op2"]
        assert dict(_skills(built).skills) == {}


class TestAServiceThatExceedsTheBudget:
    async def test_it_is_offered_to_scripts_instead_of_failing_the_build(self):
        built, _ = await _build({"svc": service("svc", endpoints_to_exceed_budget())})

        assert set(_skills(built).skills) == {"mcp_svc_skill"}
        assert not any(name.startswith("svc_") for name in _tool_names(built))

    async def test_the_skill_catalog_can_find_it(self):
        built, _ = await _build({"svc": service("svc", endpoints_to_exceed_budget())})

        backend = built["skill_backend"]
        assert isinstance(backend, InMemorySkillBackend)
        skill = await backend.get_skill_metadata("mcp_svc_skill")

        assert skill is not None
        assert skill.mcp is not None and skill.mcp.server == "svc"

    async def test_a_script_reaches_every_endpoint_of_it(self):
        count = endpoints_to_exceed_budget()

        built, _ = await _build({"svc": service("svc", count)})

        skills = _skills(built)
        assert [skills.resolve_tool("mcp_svc_skill", f"op{index}") for index in (0, count - 1)] == [
            "mcp__svc__op0",
            f"mcp__svc__op{count - 1}",
        ]

    @pytest.mark.parametrize(
        ("no_builtin_tools", "enable_shell_tools"),
        [pytest.param(False, False, id="shell-off"), pytest.param(True, True, id="no-builtin-tools")],
    )
    async def test_it_is_refused_when_the_agent_cannot_run_scripts(
        self, no_builtin_tools: bool, enable_shell_tools: bool
    ):
        with pytest.raises(ConfigIncompleteError) as raised:
            await _build(
                {"svc": service("svc", endpoints_to_exceed_budget())},
                no_builtin_tools=no_builtin_tools,
                enable_shell_tools=enable_shell_tools,
            )

        assert raised.value.error_code == "external_tools_require_shell"


class TestServicesThatDoNotLoad:
    async def test_a_load_that_raises_stops_the_assembly(self):
        with pytest.raises(ConfigIncompleteError) as raised:
            await _build({"svc": ValueError("Invalid spec URL")})

        assert raised.value.error_code == "openapi_load_failed"

    async def test_a_service_without_a_usable_endpoint_stops_the_assembly(self):
        with pytest.raises(ConfigIncompleteError) as raised:
            await _build({"svc": service("svc", 2, selected_endpoints=["nonexistent_operation"])})

        assert raised.value.error_code == "openapi_load_failed"

    async def test_a_service_that_loads_keeps_the_agent_working_when_another_does_not(self):
        built, _ = await _build({"bad": ValueError("bad spec"), "good": service("good", 1)})

        assert _tool_names(built) == ["good_op0"]

    async def test_disabled_services_are_never_loaded(self):
        built, bridge = await _build({}, disabled=("off",))

        bridge.load_service.assert_not_called()
        assert _tool_names(built) == []
