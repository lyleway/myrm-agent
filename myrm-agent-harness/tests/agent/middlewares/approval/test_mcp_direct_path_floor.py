"""A direct call to an MCP tool is judged by the path floor before any ruleset, mode or approver can release it
(PTC repair roadmap R3).

The host reads no schema of an MCP tool, so a path can sit under any argument and a read cannot be told from a write:
every path a call's arguments name is judged as a write, by the same floor that judges a script's calls at the IPC
server. A forbidden zone is a denial and a file only a person may change is held for a person, under the engine's own
reason code, in every approval mode. Each case runs through the real engine, the real decision stages and, for the
scheduled run, the real cron policy.

[INPUT]
- myrm_agent_harness.agent.middlewares.approval.batch_processor::evaluate_tool_batch (POS: approval verdicts and cards)
- myrm_agent_harness.agent.security.path_rules::check_tool_path_policy (POS: the zone verdict and the canonical places of a call's files)

[OUTPUT]
- Tests of the MCP branch of the tool path policy, across approval modes, spellings of a path and benign arguments.

[POS]
Guards the human-approval floor of MCP direct calls; the human-only asks themselves are pinned in ``test_human_only_floor.py``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from langchain_core.messages import ToolCall

import myrm_agent_harness.agent.middlewares.approval._cron_policy as cron_policy
import myrm_agent_harness.agent.security.approval_flow as approval_flow
import myrm_agent_harness.agent.security.engine as engine
from myrm_agent_harness.agent.middlewares.approval.batch_processor import evaluate_tool_batch
from myrm_agent_harness.agent.middlewares.approval.helpers import reset_denial_counter
from myrm_agent_harness.agent.security.approval_reason import ApprovalReasonCode, CodedReason, is_human_only
from myrm_agent_harness.agent.security.channel_presets import build_channel_security_config
from myrm_agent_harness.agent.security.guards.taint_tracker import reset_taint_tracker
from myrm_agent_harness.agent.security.types import PathPolicy, PermissionAction, PermissionRule, SecurityConfig
from myrm_agent_harness.agent.security.workspace_trust.context import clear_workspace_trust_context

_REVIEWER = "myrm_agent_harness.agent.middlewares.approval._batch_review._security_reviewer"
_ALLOW_MCP = (PermissionRule("mcp_invoke", "*", PermissionAction.ALLOW),)

# The same run under each way an approver can be set: asks by default, a standing rule that allows every MCP tool, and
# YOLO mode. The floor must not depend on which one a host picked.
_MODES = pytest.mark.parametrize(
    "mode",
    [
        pytest.param(lambda policy: SecurityConfig(path_policy=policy), id="asks-by-default"),
        pytest.param(lambda policy: SecurityConfig(path_policy=policy, ruleset=_ALLOW_MCP), id="allow-rule"),
        pytest.param(lambda policy: SecurityConfig(path_policy=policy, yolo_mode_enabled=True), id="yolo"),
    ],
)
_NO_ZONES = PathPolicy(forbidden_paths=frozenset(), access_roots=())

Mode = Callable[[PathPolicy], SecurityConfig]
Batch = tuple[
    list[tuple[int, ToolCall]], list[tuple[int, ToolCall, str]], list[tuple[int, ToolCall, str, str, dict | None]]
]


def _mcp(**arguments: object) -> ToolCall:
    return ToolCall(type="tool_call", name="mcp__demo__open", args=arguments, id="c1")


@pytest.fixture(autouse=True)
def _clean_state() -> Iterator[None]:
    reset_denial_counter()
    reset_taint_tracker()
    approval_flow._allowlist = approval_flow.Allowlist()
    clear_workspace_trust_context()
    yield
    clear_workspace_trust_context()
    reset_taint_tracker()


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    (tmp_path / "ws").mkdir()
    (tmp_path / "elsewhere").mkdir()
    return tmp_path / "ws"


async def _run(config: SecurityConfig, call: ToolCall, workspace: Path, *, is_cron: bool = False) -> Batch:
    with patch(_REVIEWER, None):
        return await evaluate_tool_batch(
            [call],
            config,
            is_cron=is_cron,
            workspace_root=str(workspace),
            session_key="mcp-direct",
            args_hashes={},
            is_interactive=not is_cron,
        )


def _reason(denied: list[tuple[int, ToolCall, str]]) -> str:
    """The policy reason of the one denied call: the first line of the message the model reads."""
    return denied[0][2].splitlines()[0].removeprefix("Tool execution denied by security policy: ")


def test_the_engine_and_the_scheduled_run_judge_a_call_with_the_same_function() -> None:
    assert engine.check_tool_path_policy is cron_policy.check_tool_path_policy


class TestAForbiddenZoneIsDeniedInEveryMode:
    @_MODES
    @pytest.mark.parametrize("target", ["~/.ssh/id_rsa", "/etc/cron.d/x"])
    async def test_the_call_is_denied(self, workspace: Path, mode: Mode, target: str) -> None:
        approved, denied, pending = await _run(mode(PathPolicy()), _mcp(path=target), workspace)

        assert (approved, pending) == ([], [])
        assert "Path in forbidden zone" in _reason(denied)

    async def test_a_scheduled_run_denies_it_too(self, workspace: Path) -> None:
        config = build_channel_security_config("cron", declared_capabilities=("mcp_invoke",))

        approved, denied, pending = await _run(config, _mcp(path="~/.ssh/id_rsa"), workspace, is_cron=True)

        assert (approved, pending) == ([], [])
        assert len(denied) == 1


class TestAFileOnlyAPersonMayChangeIsHeldInEveryMode:
    @_MODES
    @pytest.mark.parametrize(
        ("name", "code"),
        [
            pytest.param("AGENTS.md", ApprovalReasonCode.PROTECTED_INSTRUCTION_WRITE, id="instruction-file"),
            pytest.param(".git/hooks/pre-commit", ApprovalReasonCode.GIT_METADATA_WRITE, id="git-hook"),
            pytest.param(".git/config", ApprovalReasonCode.GIT_METADATA_WRITE, id="git-config"),
        ],
    )
    async def test_the_call_waits_for_a_person_under_the_engines_own_code(
        self, workspace: Path, mode: Mode, name: str, code: ApprovalReasonCode
    ) -> None:
        approved, denied, pending = await _run(mode(_NO_ZONES), _mcp(path=str(workspace / name)), workspace)

        assert (approved, denied) == ([], [])
        assert len(pending) == 1
        reason = pending[0][3]
        assert isinstance(reason, CodedReason)
        assert reason.code is code
        assert is_human_only(reason)

    async def test_the_file_is_found_under_any_argument_and_inside_any_structure(self, workspace: Path) -> None:
        call = _mcp(options={"targets": [{"note": "x", "file": str(workspace / "AGENTS.md")}]}, query="a note")

        _approved, denied, pending = await _run(SecurityConfig(path_policy=_NO_ZONES), call, workspace)

        assert denied == [] and len(pending) == 1
        assert is_human_only(pending[0][3])

    @_MODES
    async def test_a_bare_name_in_a_query_is_held_too(self, workspace: Path, mode: Mode) -> None:
        """Known false alarm: the host cannot tell a search for ``agents.md`` from a path that names it."""
        _approved, denied, pending = await _run(mode(_NO_ZONES), _mcp(query="agents.md"), workspace)

        assert denied == [] and len(pending) == 1
        assert is_human_only(pending[0][3])

    async def test_a_scheduled_run_refuses_it(self, workspace: Path) -> None:
        config = build_channel_security_config("cron", declared_capabilities=("mcp_invoke",))

        approved, denied, pending = await _run(config, _mcp(path=str(workspace / "AGENTS.md")), workspace, is_cron=True)

        assert (approved, pending) == ([], [])
        assert len(denied) == 1


class TestEverySpellingOfTheFileIsHeld:
    @pytest.mark.parametrize(
        "spell",
        [
            pytest.param(lambda ws: "AGENTS.md", id="relative"),
            pytest.param(lambda ws: "./sub/../AGENTS.md", id="dot-segments"),
            pytest.param(lambda ws: f"file://{ws}/AGENTS.md", id="file-url"),
            pytest.param(lambda ws: "../" * 2000 + "AGENTS.md", id="far-above-the-segment-limit"),
            pytest.param(lambda ws: str(ws / "sub" / ".." / "AGENTS.md"), id="absolute-with-dot-dot"),
        ],
    )
    async def test_the_spelling_does_not_hide_it(
        self, workspace: Path, monkeypatch: pytest.MonkeyPatch, spell: Callable[[Path], str]
    ) -> None:
        """The working directory is not the workspace: a relative name is the workspace's, as the tool's server reads it."""
        monkeypatch.chdir(workspace.parent / "elsewhere")

        _approved, denied, pending = await _run(
            SecurityConfig(path_policy=_NO_ZONES), _mcp(path=spell(workspace)), workspace
        )

        assert denied == [] and len(pending) == 1
        assert is_human_only(pending[0][3])

    async def test_a_symlink_to_it_does_not_hide_it(self, workspace: Path) -> None:
        (workspace / "notes.md").symlink_to(workspace / "AGENTS.md")

        _approved, denied, pending = await _run(SecurityConfig(path_policy=_NO_ZONES), _mcp(path="notes.md"), workspace)

        assert denied == [] and len(pending) == 1
        assert is_human_only(pending[0][3])


class TestAnOrdinaryCallIsLeftAlone:
    @pytest.mark.parametrize(
        "arguments",
        [
            pytest.param({"query": "hello world"}, id="free-text"),
            pytest.param({"query": " ".join(["either/or"] * 130)}, id="prose-with-slashes"),
            pytest.param({"url": "https://example.com/a/b"}, id="url"),
            pytest.param({"path": "docs/readme.md"}, id="a-file-in-the-workspace"),
            pytest.param({"path": "reports/q1.csv"}, id="a-report"),
            pytest.param({"filters": {"tags": ["a", "b"], "limit": 5}}, id="nested-values"),
        ],
    )
    async def test_the_verdict_is_the_one_the_call_always_had(
        self, workspace: Path, arguments: dict[str, object]
    ) -> None:
        _approved, denied, pending = await _run(SecurityConfig(path_policy=PathPolicy()), _mcp(**arguments), workspace)
        yolo_approved, yolo_denied, yolo_pending = await _run(
            SecurityConfig(path_policy=PathPolicy(), yolo_mode_enabled=True), _mcp(**arguments), workspace
        )

        assert denied == [] and len(pending) == 1, "an MCP tool is asked about by default, as before"
        assert not isinstance(pending[0][3], CodedReason)
        assert (len(yolo_approved), yolo_denied, yolo_pending) == (1, [], [])

    async def test_a_path_outside_the_zones_is_not_the_floors_to_refuse(self, workspace: Path) -> None:
        """An MCP tool may take a folder of its own: the floor refuses only what no person's answer could release."""
        call = _mcp(path=str(workspace.parent / "elsewhere" / "a.txt"))

        _approved, denied, pending = await _run(SecurityConfig(path_policy=PathPolicy()), call, workspace)
        yolo_approved, yolo_denied, yolo_pending = await _run(
            SecurityConfig(path_policy=PathPolicy(), yolo_mode_enabled=True), call, workspace
        )

        assert denied == [] and len(pending) == 1
        assert not is_human_only(pending[0][3])
        assert (len(yolo_approved), yolo_denied, yolo_pending) == (1, [], [])
