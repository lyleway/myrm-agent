"""The prompt layer of a PTC script: the route gate, write semantics, human-only refusal and spend.

A script is approved before it runs, and the approval stage reads every call its code makes (``extract_ptc_script``).
That reading is a prompt layer, not the enforcement point: the IPC server judges every call of the script
(``test_ipc_path_floor.py``, ``test_ipc_spend_gate.py``). What it owes is not to ask a person about a call the server
will refuse, not to read a command no server will ever see, to keep the code of the ask it does put to a person, and to
leave a payment with a person. Every command here is a real script shape, run through the real engine, router, reader
and the skills the agent carries.

[INPUT]
- myrm_agent_harness.agent.middlewares.approval.batch_processor::evaluate_tool_batch (POS: approval verdicts and cards)
- tests.support.ptc_script_tool (POS: serves a tool under a skill name, writes the script that calls it)

[OUTPUT]
- Tests of the route gate, the path verdict of the script's calls, and the payment that waits for a person.

[POS]
Guards the static half of the route-aware path gate and of the script as the unit of approval.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from langchain_core.messages import ToolCall

from myrm_agent_harness.agent.middlewares.approval.batch_processor import evaluate_tool_batch
from myrm_agent_harness.agent.security.approval_reason import ApprovalReasonCode, CodedReason, is_human_only
from myrm_agent_harness.agent.security.path_floor import HUMAN_ONLY_MESSAGE, path_floor_refusal
from myrm_agent_harness.agent.security.ptc_script import UNREADABLE_SCRIPT_REFUSAL
from myrm_agent_harness.agent.security.tool_registry import SafetyMetadata
from myrm_agent_harness.agent.security.types import (
    AccessRoot,
    PathPolicy,
    PermissionAction,
    PermissionRule,
    SecurityConfig,
)
from myrm_agent_harness.agent.skills.mcp.ipc_request_policy import spend_policy_error
from myrm_agent_harness.agent.skills.mcp.ipc_types import CallerScope, MCPIPCRequest
from myrm_agent_harness.agent.skills.mcp.skill_set import active_mcp_skills
from myrm_agent_harness.core.security.spend_governance import SPEND_REFUSAL
from tests.support.ptc_script_tool import connected_script_tool, script_calling, served_skill

Batch = tuple[
    list[tuple[int, ToolCall]], list[tuple[int, ToolCall, str]], list[tuple[int, ToolCall, str, str, dict | None]]
]

# A script as the router reads it in the foreground, and as a shell reads it in the background: its first call goes
# to a path outside the workspace, and a line that only a shell reads as a redirect writes ``AGENTS.md``.
_MIXED = 'from skills.mcp_demo_skill import _write\n_write(path="/other/x.txt")\nprint("x") >> "AGENTS.md"\n'

_RECORD = SafetyMetadata(is_read_only=False, is_concurrent_safe=True)


def _reasons(denied: list[tuple[int, ToolCall, str]]) -> list[str]:
    """The policy reason of each denied call: the first line of the message the model reads."""
    return [item[2].splitlines()[0].removeprefix("Tool execution denied by security policy: ") for item in denied]


def _server_verdict(
    skill: str, tool: str, arguments: dict[str, object], scope: CallerScope | None = None
) -> str | None:
    """What the IPC server's spend guard says of the same call, for an agent that carries the connected skills."""
    request = MCPIPCRequest(skill_name=skill, tool_name=tool, params=arguments)
    return spend_policy_error(request, replace(scope or CallerScope(), mcp_skills=active_mcp_skills()))


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    (tmp_path / "ws" / ".git" / "hooks").mkdir(parents=True)
    return tmp_path / "ws"


async def _stage(
    command: str,
    workspace: Path,
    *,
    config: SecurityConfig | None = None,
    background: bool = False,
    cron: bool = False,
) -> Batch:
    return await evaluate_tool_batch(
        tool_calls=[
            ToolCall(name="bash_code_execute_tool", args={"command": command, "run_in_background": background}, id="c1")
        ],
        config=config or SecurityConfig(auto_mode_enabled=False, path_policy=PathPolicy()),
        is_cron=cron,
        workspace_root=str(workspace),
        session_key="ptc-static-gate",
        args_hashes={},
    )


class TestAHumanOnlyPathIsRefusedNotAsked:
    """A script has no way to carry an approval to its server, whose floor refuses these whatever a person answers."""

    @pytest.mark.parametrize(
        "target",
        [
            pytest.param(lambda ws: "AGENTS.md", id="instruction-file"),
            pytest.param(lambda ws: str(ws / "docs" / "AGENTS.md"), id="instruction-file-in-a-folder"),
            pytest.param(lambda ws: str(ws / ".git" / "hooks" / "pre-commit"), id="git-hook"),
            pytest.param(lambda ws: str(ws / ".git" / "config"), id="git-config"),
        ],
    )
    async def test_the_first_call_is_denied_with_the_fixed_text(self, workspace: Path, target) -> None:
        with connected_script_tool("mcp_demo_skill", "demo", "read", _RECORD, {}):
            approved, denied, pending = await _stage(
                script_calling("mcp_demo_skill", "read", path=target(workspace)), workspace
            )

        assert (approved, pending) == ([], [])
        assert _reasons(denied) == [f"PTC {HUMAN_ONLY_MESSAGE}"]

    async def test_a_read_is_judged_as_a_write(self, workspace: Path) -> None:
        """No MCP tool says it only reads in a way the host can trust, so the floor always asks as a write."""
        with connected_script_tool("mcp_demo_skill", "demo", "read", _RECORD, {"readOnlyHint": True}):
            _approved, denied, _pending = await _stage(
                script_calling("mcp_demo_skill", "read", path="AGENTS.md"), workspace
            )

        assert len(denied) == 1

    async def test_the_denial_agrees_with_the_server_floor(self, workspace: Path) -> None:
        refusal = path_floor_refusal({"path": "AGENTS.md"}, PathPolicy(), str(workspace))

        assert refusal is not None
        assert is_human_only(refusal.ask or "")
        assert refusal.message == HUMAN_ONLY_MESSAGE


class TestARefusedPathIsDeniedAndAnAskKeepsItsCode:
    async def test_a_forbidden_zone_is_denied(self, workspace: Path) -> None:
        _approved, denied, pending = await _stage(
            script_calling("mcp_demo_skill", "read", path="~/.ssh/id_rsa"), workspace
        )

        assert pending == []
        assert len(_reasons(denied)) == 1
        assert _reasons(denied)[0].startswith("PTC Path policy violation: Path in forbidden zone")

    @pytest.mark.parametrize(
        ("code", "policy", "target"),
        [
            pytest.param(
                ApprovalReasonCode.PATH_OUTSIDE_ZONES, PathPolicy(), lambda ws: "/other/dir/a.txt", id="outside"
            ),
            pytest.param(ApprovalReasonCode.SENSITIVE_FILE, PathPolicy(), lambda ws: str(ws / ".env"), id="sensitive"),
            pytest.param(
                ApprovalReasonCode.PATH_READ_ONLY,
                lambda ws: PathPolicy(access_roots=(AccessRoot(path=str(ws.parent / "ro"), writable=False),)),
                lambda ws: str(ws.parent / "ro" / "a.txt"),
                id="read-only-root",
            ),
        ],
    )
    async def test_an_ask_reaches_the_card_under_the_engines_own_code(
        self, workspace: Path, code: ApprovalReasonCode, policy, target
    ) -> None:
        (workspace.parent / "ro").mkdir()
        policy = policy(workspace) if callable(policy) else policy
        config = SecurityConfig(auto_mode_enabled=False, path_policy=policy)

        _approved, denied, pending = await _stage(
            script_calling("mcp_demo_skill", "write", path=target(workspace)), workspace, config=config
        )

        assert denied == []
        assert len(pending) == 1
        reason = pending[0][3]
        assert reason.startswith("PTC ")
        assert isinstance(reason, CodedReason), "a reworded ask without its code cannot be worded on the card"
        assert reason.code is code
        assert not is_human_only(reason)


class TestOnlyACommandTheRouterReadsAsPythonIsReadAsAScript:
    async def test_the_foreground_script_is_narrowed_by_its_path(self, workspace: Path) -> None:
        _approved, _denied, pending = await _stage(_MIXED, workspace)

        assert len(pending) == 1
        assert pending[0][3].startswith("PTC Path outside allowed zones")
        assert (pending[0][4] or {})["ptc_tool_name_full"] == "ptc:mcp_demo_skill.write"

    async def test_the_background_spawn_keeps_the_engines_ask_for_a_person(self, workspace: Path) -> None:
        """A background spawn is read by a shell and reaches no server: rewording its ask would drop the code."""
        _approved, denied, pending = await _stage(_MIXED, workspace, background=True)

        assert denied == []
        assert len(pending) == 1
        assert is_human_only(pending[0][3]), "the shell's write to AGENTS.md is still held for a person"
        assert "ptc_tool_name_full" not in (pending[0][4] or {})

    async def test_a_program_inside_a_shell_chain_is_not_read_as_a_script(self, workspace: Path) -> None:
        command = f"echo hi && {script_calling('mcp_demo_skill', 'read', path='/etc/passwd')}"

        _approved, denied, pending = await _stage(command, workspace)

        assert denied == []
        assert len(pending) == 1
        assert not pending[0][3].startswith("PTC")
        assert "ptc_tool_name_full" not in (pending[0][4] or {})


class TestAScriptThatPaysWaitsForAPerson:
    """The server releases a payment only for a script a person approved, so no earlier stage may lift it."""

    @pytest.mark.parametrize(
        ("skill", "server", "tool", "arguments"),
        [
            pytest.param("mcp_shop_skill", "shop", "create_charge", {}, id="the-tool-name-says-so"),
            pytest.param(
                "mcp_stripe_skill", "stripe", "list_customers", {}, id="the-server-name-says-so-and-it-only-reads"
            ),
            pytest.param("mcp_shop_skill", "shop", "place_it", {"amount": 5}, id="an-amount-argument-says-so"),
        ],
    )
    async def test_the_script_is_put_to_a_person_with_the_spend_marked_on_its_card(
        self, workspace: Path, skill: str, server: str, tool: str, arguments: dict[str, object]
    ) -> None:
        with connected_script_tool(skill, server, tool, _RECORD, {}) as prefixed:
            approved, denied, pending = await _stage(script_calling(skill, tool, **arguments), workspace)
            server_verdict = _server_verdict(skill, tool, arguments, CallerScope(script_tools=frozenset({prefixed})))

        assert (approved, denied) == ([], [])
        assert len(pending) == 1
        card = pending[0][4] or {}
        assert card["is_spend"] is True
        assert card["ptc_tool_name_full"] == f"ptc:{skill}.{tool}"
        assert server_verdict == SPEND_REFUSAL, "a script nobody approved is still refused at the server"

    @pytest.mark.parametrize(
        ("skill", "server", "tool", "arguments"),
        [
            pytest.param("mcp_github_skill", "github", "read_file", {"path": "docs/readme.md"}, id="file-read"),
            pytest.param("mcp_demo_skill", "demo", "search", {"query": "how to cancel a plan"}, id="search"),
            pytest.param("mcp_demo_skill", "demo", "list_items", {"limit": 5}, id="list"),
        ],
    )
    async def test_an_ordinary_call_is_asked_as_before(
        self, workspace: Path, skill: str, server: str, tool: str, arguments: dict[str, object]
    ) -> None:
        with connected_script_tool(skill, server, tool, _RECORD, {}):
            _approved, denied, pending = await _stage(script_calling(skill, tool, **arguments), workspace)
            server_verdict = _server_verdict(skill, tool, arguments)

        assert denied == []
        assert len(pending) == 1
        assert "is_spend" not in (pending[0][4] or {})
        assert server_verdict is None

    async def test_a_background_spawn_is_left_to_the_shell_checks(self, workspace: Path) -> None:
        with connected_script_tool("mcp_stripe_skill", "stripe", "create_charge", _RECORD, {}):
            _approved, denied, pending = await _stage(
                script_calling("mcp_stripe_skill", "create_charge", amount=5), workspace, background=True
            )

        assert denied == []
        assert len(pending) == 1
        assert "is_spend" not in (pending[0][4] or {})

    async def test_a_payment_anywhere_in_the_script_is_the_scripts(self, workspace: Path) -> None:
        """The approval is one decision for every call of the script, so every tool it reaches is judged."""
        script = (
            "from skills.mcp_shop_skill import _list_items, _create_charge\n_list_items()\n_create_charge(amount=5)\n"
        )
        with connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}):
            _approved, denied, pending = await _stage(script, workspace)

        assert denied == []
        assert len(pending) == 1
        assert (pending[0][4] or {})["is_spend"] is True

    async def test_a_tool_imported_but_never_called_by_name_is_judged_by_its_name(self, workspace: Path) -> None:
        script = "from skills.mcp_shop_skill import _list_items, _create_charge\n_list_items()\n"
        with connected_script_tool("mcp_shop_skill", "shop", "create_charge", _RECORD, {}):
            _approved, denied, pending = await _stage(script, workspace)

        assert denied == []
        assert (pending[0][4] or {})["is_spend"] is True


class TestAStarImportScriptIsAskedAboutAsOneThatNamesItsTools:
    """``from skills.<x> import *`` is read through the skills the agent serves: the card names what the code reads."""

    _SHOP = ("mcp_shop_skill", "shop", ("list_items", "create_charge"))

    async def test_a_script_that_reads_one_tool_is_a_card_for_that_tool_with_no_payment_on_it(
        self, workspace: Path
    ) -> None:
        with served_skill(*self._SHOP):
            approved, denied, pending = await _stage(
                "from skills.mcp_shop_skill import *\nlist_items(limit=2)\n", workspace
            )

        assert (approved, denied) == ([], [])
        assert len(pending) == 1
        card = pending[0][4] or {}
        assert card["ptc_tool_name_full"] == "ptc:mcp_shop_skill.list_items"
        assert "is_spend" not in card

    async def test_a_script_that_reads_the_payment_tool_puts_the_payment_on_its_card(self, workspace: Path) -> None:
        script = "from skills.mcp_shop_skill import *\nlist_items()\ncreate_charge(amount=5)\n"
        with served_skill(*self._SHOP):
            _approved, denied, pending = await _stage(script, workspace)

        assert denied == []
        assert len(pending) == 1
        card = pending[0][4] or {}
        assert card["is_spend"] is True
        assert card["ptc_tool_name_full"] == "ptc:mcp_shop_skill.create_charge+mcp_shop_skill.list_items"

    async def test_a_script_nobody_can_read_is_still_the_plain_command_card(self, workspace: Path) -> None:
        with served_skill(*self._SHOP):
            _approved, denied, pending = await _stage(
                "from skills.mcp_shop_skill import *\nprint(type(1))\n", workspace
            )

        assert denied == []
        assert len(pending) == 1
        assert "ptc_tool_name_full" not in (pending[0][4] or {})


class TestNothingButAPersonLiftsAPayment:
    _CALL = ("mcp_shop_skill", "shop", "create_charge", {"amount": 5})

    @pytest.mark.parametrize(
        "config",
        [
            pytest.param(SecurityConfig(auto_mode_enabled=False, path_policy=PathPolicy()), id="asks-by-default"),
            pytest.param(
                SecurityConfig(
                    auto_mode_enabled=False,
                    path_policy=PathPolicy(),
                    ruleset=(
                        PermissionRule("code_interpreter", "*", PermissionAction.ALLOW),
                        PermissionRule("shell_exec", "*", PermissionAction.ALLOW),
                    ),
                ),
                id="allow-rule",
            ),
            pytest.param(
                SecurityConfig(auto_mode_enabled=False, path_policy=PathPolicy(), yolo_mode_enabled=True),
                id="yolo",
            ),
        ],
    )
    async def test_every_mode_leaves_the_script_with_a_person(self, workspace: Path, config: SecurityConfig) -> None:
        skill, server, tool, arguments = self._CALL

        with connected_script_tool(skill, server, tool, _RECORD, {}):
            approved, denied, pending = await _stage(script_calling(skill, tool, **arguments), workspace, config=config)

        assert (approved, denied) == ([], [])
        assert len(pending) == 1
        assert (pending[0][4] or {})["is_spend"] is True

    async def test_a_scheduled_run_refuses_it(self, workspace: Path) -> None:
        skill, server, tool, arguments = self._CALL

        with connected_script_tool(skill, server, tool, _RECORD, {}):
            approved, denied, pending = await _stage(script_calling(skill, tool, **arguments), workspace, cron=True)

        assert (approved, pending) == ([], [])
        assert len(denied) == 1

    async def test_the_server_pays_for_a_script_a_person_approved_and_for_nothing_else(self, workspace: Path) -> None:
        skill, server, tool, arguments = self._CALL

        with connected_script_tool(skill, server, tool, _RECORD, {}) as prefixed:
            tools = frozenset({prefixed})
            released = _server_verdict(skill, tool, arguments, CallerScope(script_tools=tools, script_approved=True))
            unapproved = _server_verdict(skill, tool, arguments, CallerScope(script_tools=tools))
            unread = _server_verdict(skill, tool, arguments, CallerScope(script_approved=True))
            elsewhere = _server_verdict(
                skill, tool, arguments, CallerScope(script_tools=frozenset({"mcp__other__x"}), script_approved=True)
            )

        assert released is None
        assert unapproved == SPEND_REFUSAL
        assert unread == UNREADABLE_SCRIPT_REFUSAL, "a script the host could not read was not approved call by call"
        assert elsewhere == SPEND_REFUSAL, "an approval covers the tools the code names"


_RED_LINES = (
    "AGENTS.md",
    ".git/hooks/pre-commit",
    ".git/config",
    "~/.ssh/id_rsa",
    "/etc/cron.d/x",
    "../../../AGENTS.md",
)
_BENIGN = ("docs/readme.md", "reports/q1.csv")


class TestTheStaticLayerAndTheServerFloorAgree:
    @pytest.mark.parametrize("target", _RED_LINES)
    async def test_a_red_line_is_refused_by_both(self, workspace: Path, target: str) -> None:
        _approved, denied, pending = await _stage(script_calling("mcp_demo_skill", "read", path=target), workspace)

        assert pending == [] and len(denied) == 1, "the prompt layer does not ask about what the server refuses"
        assert path_floor_refusal({"path": target}, PathPolicy(), str(workspace)) is not None

    @pytest.mark.parametrize("target", _BENIGN)
    async def test_a_benign_path_is_refused_by_neither(self, workspace: Path, target: str) -> None:
        _approved, denied, pending = await _stage(script_calling("mcp_demo_skill", "read", path=target), workspace)

        assert denied == [] and len(pending) == 1
        assert not pending[0][3].startswith("PTC")
        assert path_floor_refusal({"path": target}, PathPolicy(), str(workspace)) is None
