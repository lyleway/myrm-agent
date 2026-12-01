"""A script the host read whole may call only the tools its code names (PTC repair roadmap T1b).

[INPUT]
- myrm_agent_harness.agent.skills.mcp.ipc_request_policy::script_tools_policy_error, first_refusal (POS: the per-request gates)
- tests.support.ipc_probe, tests.support.ptc_script_tool (POS: the request handler with a recording stand-in for the proxy; a served tool)

[OUTPUT]
- Tests of the tool-set gate: what it limits, what it leaves alone, and where it stands among the gates.

[POS]
The approval stages judge the tools a script's code names; this gate keeps the calls the script really sends to that set,
so a hand-written socket call or a skill function the reader did not follow cannot reach a tool nobody judged.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from myrm_agent_harness.agent.security.tool_registry import SafetyMetadata
from myrm_agent_harness.agent.skills.mcp import proxy_service as proxy_service_module
from myrm_agent_harness.agent.skills.mcp.builtin_registry import BUILTIN_SKILL_NAME
from myrm_agent_harness.agent.skills.mcp.ipc_request_policy import first_refusal, script_tools_policy_error
from myrm_agent_harness.agent.skills.mcp.ipc_types import CallerScope, MCPIPCRequest
from myrm_agent_harness.agent.skills.mcp.skill_set import active_mcp_skills
from tests.support.ipc_probe import RecordingService, ipc_call, ipc_server
from tests.support.ptc_script_tool import connected_script_tool

_RECORD = SafetyMetadata(is_read_only=False, is_concurrent_safe=True)
_REFUSAL = "the script's code does not name it"


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> RecordingService:
    recording = RecordingService()
    monkeypatch.setattr(proxy_service_module, "MCPSkillProxyService", lambda _skills, _images: recording)
    return recording


def _request(skill: str, tool: str) -> MCPIPCRequest:
    return MCPIPCRequest(skill_name=skill, tool_name=tool, params={})


class TestWhatTheGateLimits:
    def test_a_tool_the_code_names_is_let_through(self) -> None:
        with connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}) as tool:
            verdict = script_tools_policy_error(
                _request("mcp_shop_skill", "list_items"),
                CallerScope(script_tools=frozenset({tool}), mcp_skills=active_mcp_skills()),
            )

        assert verdict is None

    def test_the_hyphen_alias_of_a_named_tool_is_the_same_tool(self) -> None:
        with connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}) as tool:
            verdict = script_tools_policy_error(
                _request("mcp_shop_skill", "list-items"),
                CallerScope(script_tools=frozenset({tool}), mcp_skills=active_mcp_skills()),
            )

        assert verdict is None

    def test_a_tool_the_code_does_not_name_is_refused(self) -> None:
        with (
            connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}) as named,
            connected_script_tool("mcp_billing_skill", "billing", "list_invoices", _RECORD, {}),
        ):
            verdict = script_tools_policy_error(
                _request("mcp_billing_skill", "list_invoices"),
                CallerScope(script_tools=frozenset({named}), mcp_skills=active_mcp_skills()),
            )

        assert verdict is not None
        assert _REFUSAL in verdict
        assert "mcp_billing_skill.list_invoices" in verdict

    def test_an_empty_set_names_no_tool(self) -> None:
        with connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}):
            verdict = script_tools_policy_error(
                _request("mcp_shop_skill", "list_items"),
                CallerScope(script_tools=frozenset(), mcp_skills=active_mcp_skills()),
            )

        assert verdict is not None


class TestWhatTheGateLeavesAlone:
    def test_a_script_the_host_could_not_read_whole_is_not_limited_by_it(self) -> None:
        with connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}):
            verdict = script_tools_policy_error(
                _request("mcp_shop_skill", "list_items"), CallerScope(mcp_skills=active_mcp_skills())
            )

        assert verdict is None

    def test_the_hosts_own_script_tools_are_not_mcp_tools(self) -> None:
        verdict = script_tools_policy_error(
            _request(BUILTIN_SKILL_NAME, "notify"), CallerScope(script_tools=frozenset({"mcp__shop__list_items"}))
        )

        assert verdict is None

    def test_a_name_no_tool_answers_to_is_left_to_the_proxy_that_refuses_it(self) -> None:
        verdict = script_tools_policy_error(
            _request("mcp_unknown_skill", "anything"), CallerScope(script_tools=frozenset({"mcp__shop__list_items"}))
        )

        assert verdict is None


class TestTheGateAtTheServer:
    async def test_a_request_for_another_tool_never_reaches_the_proxy(
        self, tmp_path: Path, service: RecordingService
    ) -> None:
        with (
            connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}) as named,
            connected_script_tool("mcp_billing_skill", "billing", "list_invoices", _RECORD, {}),
        ):
            server = ipc_server(tmp_path, CallerScope(session_id="s1", script_tools=frozenset({named})))
            refused = await ipc_call(server, {}, skill="mcp_billing_skill", tool="list_invoices")
            allowed = await ipc_call(server, {"limit": 1}, skill="mcp_shop_skill", tool="list_items")

        assert refused["success"] is False
        assert _REFUSAL in str(refused["error"])
        assert allowed["success"] is True
        assert service.calls == [{"limit": 1}]

    async def test_it_sits_before_the_spend_guard_and_after_the_scope_limits(self) -> None:
        with connected_script_tool("mcp_shop_skill", "shop", "create_charge", _RECORD, {}):
            request = _request("mcp_shop_skill", "create_charge")
            skills = active_mcp_skills()
            elsewhere = CallerScope(script_tools=frozenset({"mcp__other__x"}), script_approved=True, mcp_skills=skills)
            read_only = CallerScope(
                script_tools=frozenset({"mcp__other__x"}), readonly_workspace=True, mcp_skills=skills
            )
            saved_file = CallerScope(script_tools=frozenset({"mcp__other__x"}), script_file=True, mcp_skills=skills)

            by_tools = await first_refusal(request, elsewhere)
            by_read_only = await first_refusal(request, read_only)
            by_saved_file = await first_refusal(request, saved_file)

        assert by_tools is not None and by_tools[0] == "script tools policy"
        assert by_read_only is not None and by_read_only[0] == "read-only policy"
        assert by_saved_file is not None and by_saved_file[0] == "saved-script policy"
