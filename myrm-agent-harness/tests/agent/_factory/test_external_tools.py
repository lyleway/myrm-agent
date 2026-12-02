"""What an agent reaches outside the host, and what becomes of a skill no script can call."""

from __future__ import annotations

import logging

import pytest

from myrm_agent_harness.agent.config.exceptions import ConfigIncompleteError
from myrm_agent_harness.agent.sub_agents.spawn_capability import (
    derive_readonly_capability,
    derive_verifier_capability,
)
from myrm_agent_harness.core.security.ocap import capability_scope
from myrm_agent_harness.core.security.tool_registry import NO_MCP_TOOL_SAFETY, McpToolSafety, SafetyMetadata
from tests.support.external_routing import mcp_server, route, spec_of
from tests.support.openapi_services import endpoints_to_exceed_budget, service

_OVER_THE_BUDGET = 1_000_000


class TestAnAgentWithoutExternalServices:
    @pytest.mark.parametrize("script_execution", [True, False])
    async def test_nothing_is_routed_and_nothing_is_refused(self, script_execution: bool):
        routed, discover, bridge_class = await route(spec_of(), script_execution=script_execution)

        assert (routed.direct_tools, routed.skills) == ([], [])
        assert routed.safety is NO_MCP_TOOL_SAFETY
        discover.assert_not_called()
        bridge_class.assert_not_called()


class TestBothKindsOfService:
    async def test_the_skills_of_both_are_offered_and_the_openapi_name_avoids_the_mcp_one(self):
        routed, _, _ = await route(
            spec_of(mcp=("shop",), openapi=("shop",)),
            mcp=[mcp_server("shop", _OVER_THE_BUDGET)],
            openapi={"shop": service("shop", endpoints_to_exceed_budget())},
        )

        assert [skill.name for skill in routed.skills] == ["mcp_shop_skill", "mcp_shop_2_skill"]
        assert routed.direct_tools == []

    async def test_the_openapi_tools_come_before_the_mcp_tools(self):
        routed, _, _ = await route(
            spec_of(mcp=("a",), openapi=("pets",)),
            mcp=[mcp_server("a", 100)],
            openapi={"pets": service("pets", 1)},
        )

        assert [tool.name for tool in routed.direct_tools] == ["pets_op0", "mcp__a__read"]
        assert routed.skills == []

    async def test_the_safety_records_are_the_ones_the_mcp_discovery_judged(self):
        record = (SafetyMetadata(is_concurrent_safe=True), {})
        safety = McpToolSafety.of({"mcp__a__read": record})

        routed, _, _ = await route(spec_of(mcp=("a",)), mcp=[mcp_server("a", 100)], safety=safety)

        assert routed.safety is safety

    async def test_a_server_that_did_not_connect_is_simply_absent(self):
        routed, _, _ = await route(spec_of(mcp=("down", "up")), mcp=[mcp_server("up", 100)])

        assert [tool.name for tool in routed.direct_tools] == ["mcp__up__read"]


class TestASkillNeedsAScript:
    async def test_an_openapi_service_over_the_budget_is_refused_when_the_agent_cannot_run_scripts(self):
        with pytest.raises(ConfigIncompleteError) as raised:
            await route(
                spec_of(openapi=("heavy",)),
                script_execution=False,
                openapi={"heavy": service("heavy", endpoints_to_exceed_budget())},
            )

        error = raised.value
        assert error.error_code == "external_tools_require_shell"
        assert set(error.user_friendly_message) == {"en", "zh"}
        assert "['heavy']" in error.technical_details

    async def test_an_mcp_server_routed_to_scripts_is_refused_the_same_way(self):
        with pytest.raises(ConfigIncompleteError) as raised:
            await route(spec_of(mcp=("big",)), script_execution=False, mcp=[mcp_server("big", _OVER_THE_BUDGET)])

        assert raised.value.error_code == "external_tools_require_shell"
        assert "['big']" in raised.value.technical_details

    async def test_tools_bound_directly_need_no_script(self):
        routed, _, _ = await route(
            spec_of(openapi=("pets",)), script_execution=False, openapi={"pets": service("pets", 1)}
        )

        assert [tool.name for tool in routed.direct_tools] == ["pets_op0"]

    async def test_the_same_services_are_accepted_when_the_agent_can_run_scripts(self):
        routed, _, _ = await route(
            spec_of(openapi=("heavy",)),
            script_execution=True,
            openapi={"heavy": service("heavy", endpoints_to_exceed_budget())},
        )

        assert [skill.name for skill in routed.skills] == ["mcp_heavy_skill"]
        assert routed.direct_tools == []

    async def test_the_user_is_told_what_to_do_in_their_own_words(self):
        with pytest.raises(ConfigIncompleteError) as raised:
            await route(
                spec_of(openapi=("heavy",)),
                script_execution=False,
                openapi={"heavy": service("heavy", endpoints_to_exceed_budget())},
            )

        shown = " ".join(raised.value.user_friendly_message.values()).lower()
        assert "code execution" in raised.value.user_friendly_message["en"].lower()
        assert "代码执行" in raised.value.user_friendly_message["zh"]
        assert not any(jargon in shown for jargon in ("ptc", "token", "schema", "shell", "mcp", "openapi"))


class TestADelegatedChildThatMayNotExecuteCode:
    """A read-only delegate holds no EXECUTE: no setting of its own makes a skill callable, so it is built without."""

    @pytest.mark.parametrize("script_execution", [True, False])
    async def test_the_skills_are_left_out_and_the_tools_that_work_without_scripts_stay(
        self, script_execution: bool, caplog: pytest.LogCaptureFixture
    ):
        with capability_scope(derive_readonly_capability("explorer")), caplog.at_level(logging.WARNING):
            routed, _, _ = await route(
                spec_of(mcp=("big", "a"), openapi=("heavy", "pets")),
                script_execution=script_execution,
                mcp=[mcp_server("big", _OVER_THE_BUDGET), mcp_server("a", 100)],
                openapi={"heavy": service("heavy", endpoints_to_exceed_budget()), "pets": service("pets", 1)},
            )

        assert routed.skills == []
        assert [tool.name for tool in routed.direct_tools] == ["pets_op0", "mcp__a__read"]
        assert "Leaving out 2 external service(s)" in caplog.text
        assert "['big', 'heavy']" in caplog.text

    async def test_a_child_that_may_execute_code_keeps_the_skills(self):
        with capability_scope(derive_verifier_capability("verifier")):
            routed, _, _ = await route(
                spec_of(openapi=("heavy",)),
                script_execution=True,
                openapi={"heavy": service("heavy", endpoints_to_exceed_budget())},
            )

        assert [skill.name for skill in routed.skills] == ["mcp_heavy_skill"]

    async def test_a_child_that_may_execute_code_is_still_refused_when_its_own_setting_turns_scripts_off(self):
        with capability_scope(derive_verifier_capability("verifier")), pytest.raises(ConfigIncompleteError) as raised:
            await route(
                spec_of(openapi=("heavy",)),
                script_execution=False,
                openapi={"heavy": service("heavy", endpoints_to_exceed_budget())},
            )

        assert raised.value.error_code == "external_tools_require_shell"

    async def test_an_agent_that_holds_no_handle_is_refused_when_its_own_setting_turns_scripts_off(self):
        with pytest.raises(ConfigIncompleteError) as raised:
            await route(
                spec_of(openapi=("heavy",)),
                script_execution=False,
                openapi={"heavy": service("heavy", endpoints_to_exceed_budget())},
            )

        assert raised.value.error_code == "external_tools_require_shell"
