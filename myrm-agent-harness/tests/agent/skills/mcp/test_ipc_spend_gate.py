"""The spend guard at the MCP IPC server: a call that looks like a payment or transfer runs only for a script a
person approved.

The approval of a script is one decision for every call its code makes, and only a person's approval of that code is a
decision about the payment. The server is the one place that sees each call of a script that was approved, auto-approved
or run in a mode that asks nothing, so it releases a payment only when the host says a person approved the script and the
script's code names the tool. These tests drive the real request handler and the real generated client in a real
subprocess, with the skill registry and the safety-record registry filled through the production functions.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

from myrm_agent_harness.agent.security.ptc_script import UNREADABLE_SCRIPT_REFUSAL
from myrm_agent_harness.agent.security.tool_registry import SafetyMetadata
from myrm_agent_harness.agent.skills.mcp import proxy_service as proxy_service_module
from myrm_agent_harness.agent.skills.mcp.builtin_registry import BUILTIN_SKILL_NAME
from myrm_agent_harness.agent.skills.mcp.client_templates import generate_ipc_client_code
from myrm_agent_harness.agent.skills.mcp.ipc_endpoint import mcp_ipc_endpoint
from myrm_agent_harness.agent.skills.mcp.ipc_request_policy import spend_policy_error
from myrm_agent_harness.agent.skills.mcp.ipc_types import CallerScope, MCPIPCRequest
from myrm_agent_harness.agent.skills.mcp.skill_set import active_mcp_skills
from myrm_agent_harness.core.security.spend_governance import SPEND_REFUSAL
from tests.support.floor_hits import floor_hit_count
from tests.support.ipc_probe import RecordingService, ipc_call, ipc_server
from tests.support.ptc_script_tool import connected_script_tool

_RECORD = SafetyMetadata(is_read_only=False, is_concurrent_safe=True)


def _spend_hits() -> tuple[float, float]:
    """The two counts of a refused payment: a script that was read, and one the host could not read."""
    return floor_hit_count("spend_ipc"), floor_hit_count("spend_ipc_unreadable")


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> RecordingService:
    recording = RecordingService()
    monkeypatch.setattr(proxy_service_module, "MCPSkillProxyService", lambda _skills, _images: recording)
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
    @pytest.mark.parametrize(
        ("read", "text", "moved"),
        [
            pytest.param(False, UNREADABLE_SCRIPT_REFUSAL, (0, 1), id="a-script-the-host-could-not-read"),
            pytest.param(True, SPEND_REFUSAL, (1, 0), id="a-script-it-read-that-nobody-approved"),
        ],
    )
    async def test_the_call_is_refused_with_the_fixed_text_of_its_case_and_the_tool_is_never_reached(
        self,
        tmp_path: Path,
        service: RecordingService,
        skill: str,
        server: str,
        tool: str,
        params: dict[str, object],
        read: bool,
        text: str,
        moved: tuple[int, int],
    ) -> None:
        before = _spend_hits()
        canonical = tool.replace("-", "_")

        with connected_script_tool(skill, server, canonical, _RECORD, {}) as named:
            scope = CallerScope(script_tools=frozenset({named}) if read else None)
            body = await ipc_call(ipc_server(tmp_path, scope), params, skill=skill, tool=tool)

        assert body["success"] is False
        assert body["error"] == text
        assert service.calls == []
        assert _spend_hits() == (before[0] + moved[0], before[1] + moved[1]), "the two refusals are counted apart"

    async def test_the_refusal_does_not_depend_on_who_the_session_is(
        self, tmp_path: Path, service: RecordingService
    ) -> None:
        for scope in (CallerScope(), CallerScope(session_id="chat_yolo", workspace_root=str(tmp_path), agent_id="a1")):
            with connected_script_tool("mcp_shop_skill", "shop", "create_charge", _RECORD, {}):
                body = await ipc_call(ipc_server(tmp_path, scope), {}, skill="mcp_shop_skill", tool="create_charge")

            assert body["error"] == UNREADABLE_SCRIPT_REFUSAL

        assert service.calls == []


class TestAPersonsApprovalReleasesAPayment:
    @staticmethod
    def _scope(tools: frozenset[str] | None, *, approved: bool) -> CallerScope:
        return CallerScope(session_id="s1", script_tools=tools, script_approved=approved)

    async def test_the_call_reaches_the_tool(self, tmp_path: Path, service: RecordingService) -> None:
        before = _spend_hits()

        with connected_script_tool("mcp_shop_skill", "shop", "create_charge", _RECORD, {}) as tool:
            scope = self._scope(frozenset({tool}), approved=True)
            body = await ipc_call(
                ipc_server(tmp_path, scope), {"amount": 5}, skill="mcp_shop_skill", tool="create_charge"
            )

        assert body["success"] is True
        assert service.calls == [{"amount": 5}]
        assert _spend_hits() == before

    async def test_a_script_nobody_approved_stays_refused(self, tmp_path: Path, service: RecordingService) -> None:
        with connected_script_tool("mcp_shop_skill", "shop", "create_charge", _RECORD, {}) as tool:
            scope = self._scope(frozenset({tool}), approved=False)
            body = await ipc_call(ipc_server(tmp_path, scope), {}, skill="mcp_shop_skill", tool="create_charge")

        assert body["error"] == SPEND_REFUSAL
        assert service.calls == []

    async def test_a_script_the_host_could_not_read_stays_refused_and_is_told_to_be_rewritten(
        self, tmp_path: Path, service: RecordingService
    ) -> None:
        """An approval of code nobody read call by call is no decision about the payment, a person's included."""
        with connected_script_tool("mcp_shop_skill", "shop", "create_charge", _RECORD, {}):
            scope = self._scope(None, approved=True)
            body = await ipc_call(ipc_server(tmp_path, scope), {}, skill="mcp_shop_skill", tool="create_charge")

        assert body["error"] == UNREADABLE_SCRIPT_REFUSAL
        assert service.calls == []

    async def test_a_tool_the_code_does_not_name_is_refused_even_for_an_approved_script(
        self, tmp_path: Path, service: RecordingService
    ) -> None:
        with (
            connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}) as named,
            connected_script_tool("mcp_billing_skill", "billing", "refund_order", _RECORD, {}),
        ):
            scope = self._scope(frozenset({named}), approved=True)
            body = await ipc_call(ipc_server(tmp_path, scope), {}, skill="mcp_billing_skill", tool="refund_order")

        assert body["success"] is False
        assert "the script's code does not name it" in str(body["error"])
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
        before = _spend_hits()

        with connected_script_tool(skill, server, tool, _RECORD, {}):
            body = await ipc_call(ipc_server(tmp_path), params, skill=skill, tool=tool)

        assert body["success"] is True
        assert service.calls == [params]
        assert _spend_hits() == before

    async def test_a_name_no_tool_answers_to_is_refused_by_the_proxy_before_any_server_is_reached(
        self, tmp_path: Path
    ) -> None:
        """The guard judges the tool the proxy would run; with none, the real proxy itself raises, and nothing runs."""
        before = _spend_hits()

        with connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}):
            body = await ipc_call(ipc_server(tmp_path), {}, skill="mcp_shop_skill", tool="Create_Charge")

        assert body["success"] is False
        assert "Tool 'Create_Charge' not found" in str(body["error"])
        assert _spend_hits() == before

    async def test_a_host_tool_is_never_judged_as_an_mcp_tool(self) -> None:
        """No MCP skill answers to the host's script tools, so a name that looks like a payment is not refused."""
        request = MCPIPCRequest(skill_name=BUILTIN_SKILL_NAME, tool_name="create_charge", params={"amount": 5})
        before = _spend_hits()

        assert spend_policy_error(request, CallerScope()) is None
        assert _spend_hits() == before


class TestTheRefusalTellsWhatTheCheckIsWorth:
    def test_it_says_what_the_check_goes_by_and_what_it_misses(self) -> None:
        assert "charge" in SPEND_REFUSAL and "amount" in SPEND_REFUSAL
        assert "also refuses tools that only read" in SPEND_REFUSAL
        assert "does not recognise a tool that moves money" in SPEND_REFUSAL

    def test_it_says_who_releases_a_payment_and_who_does_not(self) -> None:
        assert "a person approved the script" in SPEND_REFUSAL
        for not_a_person in ("allowlist", "YOLO", "reviewer", "scheduled run"):
            assert not_a_person in SPEND_REFUSAL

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


async def _run_script(scope: CallerScope, calls: list[tuple[str, str, dict[str, object]]]) -> tuple[str, str]:
    """Run a real subprocess whose script makes *calls* through the real generated client, against a real server."""
    async with mcp_ipc_endpoint(scope) as endpoint:
        client = generate_ipc_client_code(
            endpoint.socket_path, auth_token=endpoint.auth_token, trace_nonce=endpoint.trace_nonce
        )
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            f"{client}\n{_script(calls)}",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()
    return stdout.decode(), stderr.decode()


_CALLS: list[tuple[str, str, dict[str, object]]] = [
    ("mcp_shop_skill", "list_items", {"limit": 3}),
    ("mcp_billing_skill", "refund_order", {"order": "o1"}),
    ("mcp_shop_skill", "list_items", {"limit": 4}),
]


@pytest.mark.skipif(sys.platform == "win32", reason="Unix socket semantics")
async def test_a_script_whose_second_call_spends_is_stopped_by_the_ipc_server(
    service: RecordingService, tmp_path: Path
) -> None:
    """No person approved the script call by call; the guard is the last word, in a mode that asks nothing."""
    with (
        connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}),
        connected_script_tool("mcp_billing_skill", "billing", "refund_order", _RECORD, {}),
    ):
        scope = CallerScope(session_id="chat_yolo", workspace_root=str(tmp_path), mcp_skills=active_mcp_skills())
        output, stderr = await _run_script(scope, _CALLS)

    assert "ok list_items" in output, stderr
    assert "refused" in output and "Spend guard" in output
    assert "could not read this script" in output, "the model is told to rewrite it, not to have it approved"
    assert "ok refund_order" not in output
    assert service.calls == [{"limit": 3}]


@pytest.mark.skipif(sys.platform == "win32", reason="Unix socket semantics")
async def test_a_script_a_person_approved_pays_through_the_ipc_server(
    service: RecordingService, tmp_path: Path
) -> None:
    """The person read the code, which names both tools; the payment goes through, in a real script run."""
    with (
        connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}) as listing,
        connected_script_tool("mcp_billing_skill", "billing", "refund_order", _RECORD, {}) as refund,
    ):
        scope = CallerScope(
            session_id="chat_person",
            workspace_root=str(tmp_path),
            script_tools=frozenset({listing, refund}),
            script_approved=True,
            mcp_skills=active_mcp_skills(),
        )
        output, stderr = await _run_script(scope, _CALLS)

    assert "refused" not in output, stderr
    assert "ok refund_order" in output
    assert service.calls == [{"limit": 3}, {"order": "o1"}, {"limit": 4}]
