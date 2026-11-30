"""The prompt layer of a PTC script's first call: the route gate, write semantics, human-only refusal and spend guard.

A script is approved before it runs, and the approval stage reads its first call (``extract_ptc_intent``). That reading
is a prompt layer, not the enforcement point: the IPC server judges every call of the script (``test_ipc_path_floor.py``,
``test_ipc_spend_gate.py``). What it owes is not to ask a person about a call the server will refuse, not to read a
command no server will ever see, and to keep the code of the ask it does put to a person. Every command here is a real
script shape, run through the real engine, router, extractor and skill registry.

[INPUT]
- myrm_agent_harness.agent.middlewares.approval.batch_processor::evaluate_tool_batch (POS: approval verdicts and cards)
- tests.support.ptc_script_tool (POS: serves a tool under a skill name, writes the script that calls it)
- tests.support.floor_hits::floor_hit_count (POS: reads the counter of a guard's own decisions)

[OUTPUT]
- Tests of the route gate, the path verdict of the first call, and the spend DENY.

[POS]
Guards the static half of PTC repair roadmap items R9 (route-aware path gate) and R4 (spend DENY).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from langchain_core.messages import ToolCall

from myrm_agent_harness.agent.middlewares.approval.batch_processor import evaluate_tool_batch
from myrm_agent_harness.agent.security.approval_reason import ApprovalReasonCode, CodedReason, is_human_only
from myrm_agent_harness.agent.security.path_floor import HUMAN_ONLY_MESSAGE, path_floor_refusal
from myrm_agent_harness.agent.security.tool_registry import SafetyMetadata
from myrm_agent_harness.agent.security.types import (
    AccessRoot,
    PathPolicy,
    PermissionAction,
    PermissionRule,
    SecurityConfig,
)
from myrm_agent_harness.agent.skills.mcp.ipc_proxy import CallerScope, MCPIPCRequest
from myrm_agent_harness.agent.skills.mcp.ipc_request_policy import spend_policy_error
from myrm_agent_harness.core.security.spend_governance import SPEND_REFUSAL
from tests.support.floor_hits import floor_hit_count
from tests.support.ipc_probe import ipc_call, ipc_server
from tests.support.ptc_script_tool import connected_script_tool, script_calling

Batch = tuple[
    list[tuple[int, ToolCall]], list[tuple[int, ToolCall, str]], list[tuple[int, ToolCall, str, str, dict | None]]
]

# A script as the router reads it in the foreground, and as a shell reads it in the background: its first call goes
# to a path outside the workspace, and a line that only a shell reads as a redirect writes ``AGENTS.md``.
_MIXED = 'from skills.mcp_demo_skill import _write\n_write(path="/other/x.txt")\nprint("x") >> AGENTS.md\n'

_RECORD = SafetyMetadata(is_read_only=False, is_concurrent_safe=True)


def _reasons(denied: list[tuple[int, ToolCall, str]]) -> list[str]:
    """The policy reason of each denied call: the first line of the message the model reads."""
    return [item[2].splitlines()[0].removeprefix("Tool execution denied by security policy: ") for item in denied]


def _server_verdict(skill: str, tool: str, arguments: dict[str, object]) -> str | None:
    """What the IPC server's spend guard says of the same call."""
    request = MCPIPCRequest(skill_name=skill, tool_name=tool, params=arguments)
    return spend_policy_error(request, CallerScope())


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    (tmp_path / "ws" / ".git" / "hooks").mkdir(parents=True)
    return tmp_path / "ws"


async def _stage(
    command: str, workspace: Path, *, config: SecurityConfig | None = None, background: bool = False
) -> Batch:
    return await evaluate_tool_batch(
        tool_calls=[
            ToolCall(name="bash_code_execute_tool", args={"command": command, "run_in_background": background}, id="c1")
        ],
        config=config or SecurityConfig(auto_mode_enabled=False, path_policy=PathPolicy()),
        is_cron=False,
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
        assert len(_reasons(denied)) == 1 and _reasons(denied)[0].startswith("PTC Path in forbidden zone")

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


class TestASpendToolIsDenied:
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
    async def test_the_first_call_is_denied_with_the_fixed_text(
        self, workspace: Path, skill: str, server: str, tool: str, arguments: dict[str, object]
    ) -> None:
        before = floor_hit_count("spend_static")

        with connected_script_tool(skill, server, tool, _RECORD, {}):
            approved, denied, pending = await _stage(script_calling(skill, tool, **arguments), workspace)
            server_verdict = _server_verdict(skill, tool, arguments)

        assert (approved, pending) == ([], [])
        assert _reasons(denied) == [SPEND_REFUSAL]
        assert floor_hit_count("spend_static") == before + 1
        assert server_verdict == SPEND_REFUSAL, "the server judges the same call the same way"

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
        before = floor_hit_count("spend_static")

        with connected_script_tool(skill, server, tool, _RECORD, {}):
            _approved, denied, pending = await _stage(script_calling(skill, tool, **arguments), workspace)
            server_verdict = _server_verdict(skill, tool, arguments)

        assert denied == []
        assert len(pending) == 1
        assert floor_hit_count("spend_static") == before
        assert server_verdict is None

    async def test_a_background_spawn_is_left_to_the_shell_checks(self, workspace: Path) -> None:
        with connected_script_tool("mcp_stripe_skill", "stripe", "create_charge", _RECORD, {}):
            _approved, denied, pending = await _stage(
                script_calling("mcp_stripe_skill", "create_charge", amount=5), workspace, background=True
            )

        assert denied == []
        assert len(pending) == 1

    async def test_only_the_first_call_is_read_and_the_server_judges_the_rest(self, workspace: Path) -> None:
        """The intent names one call, so a spend that comes second reaches the server's guard, not this layer."""
        script = (
            "from skills.mcp_shop_skill import _list_items, _create_charge\n_list_items()\n_create_charge(amount=5)\n"
        )
        with connected_script_tool("mcp_shop_skill", "shop", "list_items", _RECORD, {}):
            _approved, denied, pending = await _stage(script, workspace)

        assert denied == []
        assert len(pending) == 1


class TestSpendIsStoppedInEveryApprovalMode:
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
        ],
    )
    async def test_a_mode_that_reads_the_script_denies_it_before_it_runs(
        self, workspace: Path, config: SecurityConfig
    ) -> None:
        skill, server, tool, arguments = self._CALL

        with connected_script_tool(skill, server, tool, _RECORD, {}):
            approved, denied, pending = await _stage(script_calling(skill, tool, **arguments), workspace, config=config)

        assert (approved, pending) == ([], [])
        assert _reasons(denied) == [SPEND_REFUSAL]

    async def test_yolo_lets_the_script_start_and_the_server_refuses_the_call(self, workspace: Path) -> None:
        """YOLO does not read a script's calls; whatever it approves still ends at the server's guard."""
        skill, server, tool, arguments = self._CALL
        config = SecurityConfig(auto_mode_enabled=False, path_policy=PathPolicy(), yolo_mode_enabled=True)

        with connected_script_tool(skill, server, tool, _RECORD, {}):
            approved, denied, pending = await _stage(script_calling(skill, tool, **arguments), workspace, config=config)
            body = await ipc_call(ipc_server(workspace.parent), arguments, skill=skill, tool=tool)

        assert (len(approved), denied, pending) == (1, [], [])
        assert body["error"] == SPEND_REFUSAL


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
