"""The spend guard at the MCP IPC server: a call that looks like a payment or transfer is refused in every approval mode
(PTC repair roadmap R4).

The approval of a script covers the script, and a person is never asked about the calls its code makes later, so the
server is the one place that sees each call of a script that was approved, auto-approved or run in a mode that asks
nothing. These tests drive the real request handler and the real generated client in a real subprocess, with the
skill registry and the safety-record registry filled through the production functions.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

from myrm_agent_harness.agent.security.tool_registry import SafetyMetadata
from myrm_agent_harness.agent.skills.mcp import proxy_service as proxy_service_module
from myrm_agent_harness.agent.skills.mcp.builtin_registry import BUILTIN_SKILL_NAME
from myrm_agent_harness.agent.skills.mcp.client_templates import generate_ipc_client_code
from myrm_agent_harness.agent.skills.mcp.ipc_endpoint import mcp_ipc_endpoint
from myrm_agent_harness.agent.skills.mcp.ipc_proxy import CallerScope, MCPIPCRequest
from myrm_agent_harness.agent.skills.mcp.ipc_request_policy import spend_policy_error
from myrm_agent_harness.core.security.spend_governance import SPEND_REFUSAL
from tests.support.floor_hits import floor_hit_count
from tests.support.ipc_probe import RecordingService, ipc_call, ipc_server
from tests.support.ptc_script_tool import connected_script_tool

_RECORD = SafetyMetadata(is_read_only=False, is_concurrent_safe=True)


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> RecordingService:
    recording = RecordingService()
    monkeypatch.setattr(proxy_service_module, "get_mcp_skill_proxy_service", lambda: recording)
    return recording


class TestASpendCallIsRefused:
    @pytest.mark.parametrize(
        ("skill", "server", "tool", "params"),
        [
            pytest.param("mcp_shop_skill", "shop", "create_charge", {}, id="the-tool-name"),
            pytest.param("mcp_shop_skill", "shop", "create-charge", {}, id="the-hyphen-alias-of-the-tool-name"),
            pytest.param("mcp_stripe_skill", "stripe", "list_customers", {}, id="the-server-name-even-for-a-read"),
            pytest.param("mcp_shop_skill", "shop", "place_it", {"amount": 5}, id="an-amount-argument"),
            pytest.param("mcp_shop_skill", "shop", "place_it", {"unit_amount": 5}, id="a-unit-amount-argument"),
        ],
    )
    async def test_the_call_is_refused_with_the_fixed_text_and_the_tool_is_never_reached(
        self, tmp_path: Path, service: RecordingService, skill: str, server: str, tool: str, params: dict[str, object]
    ) -> None:
        before = floor_hit_count("spend_ipc")
        canonical = tool.replace("-", "_")

        with connected_script_tool(skill, server, canonical, _RECORD, {}):
            body = await ipc_call(ipc_server(tmp_path), params, skill=skill, tool=tool)

        assert body["success"] is False
        assert body["error"] == SPEND_REFUSAL
        assert service.calls == []
        assert floor_hit_count("spend_ipc") == before + 1

    async def test_the_refusal_does_not_depend_on_the_scope(self, tmp_path: Path, service: RecordingService) -> None:
        for scope in (CallerScope(), CallerScope(session_id="chat_yolo", workspace_root=str(tmp_path), agent_id="a1")):
            with connected_script_tool("mcp_shop_skill", "shop", "create_charge", _RECORD, {}):
                body = await ipc_call(ipc_server(tmp_path, scope), {}, skill="mcp_shop_skill", tool="create_charge")

            assert body["error"] == SPEND_REFUSAL

        assert service.calls == []


class TestAnOrdinaryCallIsLeftAlone:
    @pytest.mark.parametrize(
        ("skill", "server", "tool", "params"),
        [
            pytest.param("mcp_github_skill", "github", "read_file", {"path": "docs/readme.md"}, id="file-read"),
            pytest.param("mcp_shop_skill", "shop", "list_items", {"limit": 5, "query": "cancel a plan"}, id="list"),
            pytest.param("mcp_shop_skill", "shop", "list_items", {"filters": {"amount": 5}}, id="a-nested-amount"),
        ],
    )
    async def test_the_call_reaches_the_tool_and_is_not_counted(
        self, tmp_path: Path, service: RecordingService, skill: str, server: str, tool: str, params: dict[str, object]
    ) -> None:
        before = floor_hit_count("spend_ipc")

        with connected_script_tool(skill, server, tool, _RECORD, {}):
            body = await ipc_call(ipc_server(tmp_path), params, skill=skill, tool=tool)

        assert body["success"] is True
        assert service.calls == [params]
        assert floor_hit_count("spend_ipc") == before

    async def test_a_name_no_tool_answers_to_is_refused_by_the_proxy_before_any_server_is_reached(
        self, tmp_path: Path
    ) -> None:
        """The guard judges the tool the proxy would run; with none, the real proxy itself raises, and nothing runs."""
        before = floor_hit_count("spend_ipc")

        with connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}):
            body = await ipc_call(ipc_server(tmp_path), {}, skill="mcp_shop_skill", tool="Create_Charge")

        assert body["success"] is False
        assert "Tool 'Create_Charge' not found" in str(body["error"])
        assert floor_hit_count("spend_ipc") == before

    async def test_a_host_tool_is_never_judged_as_an_mcp_tool(self) -> None:
        """No MCP skill answers to the host's script tools, so a name that looks like a payment is not refused."""
        request = MCPIPCRequest(skill_name=BUILTIN_SKILL_NAME, tool_name="create_charge", params={"amount": 5})
        before = floor_hit_count("spend_ipc")

        assert spend_policy_error(request, CallerScope()) is None
        assert floor_hit_count("spend_ipc") == before


class TestTheRefusalTellsWhatTheCheckIsWorth:
    def test_it_says_what_the_check_goes_by_and_what_it_misses(self) -> None:
        assert "charge" in SPEND_REFUSAL and "amount" in SPEND_REFUSAL
        assert "also refuses tools that only read" in SPEND_REFUSAL
        assert "does not recognise a tool that moves money" in SPEND_REFUSAL

    def test_it_does_not_point_at_a_way_around_the_script(self) -> None:
        assert "direct" not in SPEND_REFUSAL.lower()


def _script(calls: list[tuple[str, str, dict[str, object]]]) -> str:
    imports = "".join(f"from skills.{skill} import {function}\n" for skill, function, _ in calls)
    steps = "".join(
        f"        await {function}(**{args!r})\n        print('ok', {function!r})\n" for _, function, args in calls
    )
    return (
        f"{imports}"
        "async def main():\n"
        "    try:\n"
        f"{steps}"
        "    except Exception as error:\n"
        "        print('refused', error)\n"
        "asyncio.run(main())\n"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="Unix socket semantics")
async def test_a_script_whose_second_call_spends_is_stopped_by_the_ipc_server(
    service: RecordingService, tmp_path: Path
) -> None:
    """The approval of the script says nothing about the later calls; the guard is the last word, in a mode that asks nothing."""
    scope = CallerScope(session_id="chat_yolo", workspace_root=str(tmp_path))
    with (
        connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}),
        connected_script_tool("mcp_billing_skill", "billing", "refund_order", _RECORD, {}),
    ):
        async with mcp_ipc_endpoint(scope) as endpoint:
            client = generate_ipc_client_code(
                endpoint.socket_path, auth_token=endpoint.auth_token, trace_nonce=endpoint.trace_nonce
            )
            script = _script(
                [
                    ("mcp_shop_skill", "list_items", {"limit": 3}),
                    ("mcp_billing_skill", "refund_order", {"order": "o1"}),
                    ("mcp_shop_skill", "list_items", {"limit": 4}),
                ]
            )
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-c",
                f"{client}\n{script}",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await process.communicate()

    output = stdout.decode()
    assert "ok list_items" in output, stderr.decode()
    assert "refused" in output and "Spend guard" in output
    assert "ok refund_order" not in output
    assert service.calls == [{"limit": 3}]
