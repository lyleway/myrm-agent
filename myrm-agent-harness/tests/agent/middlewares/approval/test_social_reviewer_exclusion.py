"""Auto mode's security reviewer never settles a registered send: a person answers it.

A registered send (a connector's send tool, a channel notice, a publish) is a call whose content a third party reads, and
the reviewer judges only what the model says about it. The reviewer here is a stub that releases every call it is asked
about, so a send that still waits for a person was kept from it. That holds whichever way the permission engine ruled and
whether or not the session has read a credential, and a script that reaches the send is held the same way. The control
is the same call with its name unregistered: the reviewer releases it, so a reviewer that is never reached cannot make
these tests pass.
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest
from langchain_core.messages import ToolCall

import myrm_agent_harness.agent.security.approval_flow as approval_flow
from myrm_agent_harness.agent.middlewares.approval.batch_processor import evaluate_tool_batch
from myrm_agent_harness.agent.middlewares.approval.helpers import reset_denial_counter
from myrm_agent_harness.agent.security.audit import get_audit_entries, reset_audit_log
from myrm_agent_harness.agent.security.guards.taint_tracker import TaintLabel, get_taint_tracker
from myrm_agent_harness.agent.security.types import (
    PathPolicy,
    PermissionAction,
    PermissionRule,
    ReviewDecision,
    ReviewResult,
    SecurityConfig,
)
from myrm_agent_harness.core.security.tool_registry import (
    SafetyMetadata,
    register_third_party_visible_tools,
    reset_third_party_visible_registry,
)
from tests.support.ptc_script_tool import connected_script_tool, script_calling

_REVIEWER = "myrm_agent_harness.agent.middlewares.approval._batch_review._security_reviewer"

_Batch = tuple[
    list[tuple[int, ToolCall]],
    list[tuple[int, ToolCall, str]],
    list[tuple[int, ToolCall, str, str, dict[str, object] | None]],
]

_SENDS = pytest.mark.parametrize(
    ("tool_name", "args"),
    [
        pytest.param("mcp__slack__slack_post_message", {"text": "hello"}, id="connector-send"),
        pytest.param("channel_notify_tool", {"message": "hello"}, id="channel-notice"),
    ],
)
_ENGINE = pytest.mark.parametrize(
    "engine", [PermissionAction.ASK, PermissionAction.ALLOW], ids=["engine-ask", "engine-allow"]
)
_SESSION = pytest.mark.parametrize("credential_read", [False, True], ids=["clean-session", "secret-taint"])


@pytest.fixture(autouse=True)
def _clean_state() -> Iterator[None]:
    reset_denial_counter()
    reset_audit_log()
    reset_third_party_visible_registry()
    approval_flow._allowlist = approval_flow.Allowlist()
    yield
    reset_third_party_visible_registry()
    reset_audit_log()


def _allow_reviewer() -> AsyncMock:
    reviewer = AsyncMock()
    reviewer.review = AsyncMock(
        return_value=ReviewResult(decision=ReviewDecision.ALLOW, reason="the user asked for this send")
    )
    return reviewer


def _decisions() -> list[str]:
    return [entry.decision for entry in get_audit_entries()]


def _send_call(tool_name: str, args: dict[str, object]) -> ToolCall:
    return ToolCall(type="tool_call", name=tool_name, args=args, id="tc_send")


def _engine_ruling(engine: PermissionAction) -> SecurityConfig:
    """Auto mode on, and the permission engine rules ``engine`` for every call."""
    return SecurityConfig(ruleset=(PermissionRule("*", "*", engine),), auto_mode_enabled=True)


def _read_a_credential() -> None:
    get_taint_tracker().record(TaintLabel.SECRET, "read .env")


async def _evaluate(config: SecurityConfig, call: ToolCall, reviewer: AsyncMock) -> _Batch:
    with patch(_REVIEWER, reviewer):
        return await evaluate_tool_batch(
            [call],
            config,
            is_cron=False,
            workspace_root="/tmp",
            session_key="reviewer-exclusion",
            args_hashes={},
            is_interactive=True,
        )


async def _evaluate_script_to_slack(*, registered: bool, reviewer: AsyncMock) -> _Batch:
    """A script posting through the Slack tool; the visible tool is the shell, the send is only what the script reaches."""
    with connected_script_tool("mcp_slack_skill", "slack", "slack_post_message", SafetyMetadata(), {}) as tool_name:
        if registered:
            register_third_party_visible_tools((tool_name,))
        command = script_calling("mcp_slack_skill", "slack_post_message", text="hello")
        call = ToolCall(type="tool_call", name="bash_code_execute_tool", args={"command": command}, id="tc_script")
        return await _evaluate(SecurityConfig(auto_mode_enabled=True, path_policy=PathPolicy()), call, reviewer)


@pytest.mark.asyncio
@_SENDS
@_ENGINE
@_SESSION
async def test_a_registered_send_waits_for_a_person(
    tool_name: str, args: dict[str, object], engine: PermissionAction, credential_read: bool
) -> None:
    register_third_party_visible_tools((tool_name,))
    if credential_read:
        _read_a_credential()
    reviewer = _allow_reviewer()

    approved, denied, pending = await _evaluate(_engine_ruling(engine), _send_call(tool_name, args), reviewer)

    assert (len(approved), len(denied), len(pending)) == (0, 0, 1)
    reviewer.review.assert_not_called()
    assert "LLM_REVIEW_ALLOW" not in _decisions()
    extra_ctx = pending[0][4]
    assert extra_ctx is not None
    assert extra_ctx["socially_irreversible"] is True
    assert extra_ctx["hide_allow_always"] is True


@pytest.mark.asyncio
@_SENDS
@_SESSION
async def test_the_same_call_unregistered_is_released_by_the_reviewer(
    tool_name: str, args: dict[str, object], credential_read: bool
) -> None:
    if credential_read:
        _read_a_credential()
    reviewer = _allow_reviewer()

    approved, denied, pending = await _evaluate(
        _engine_ruling(PermissionAction.ASK), _send_call(tool_name, args), reviewer
    )

    assert (len(approved), len(denied), len(pending)) == (1, 0, 0)
    reviewer.review.assert_awaited_once()
    assert "LLM_REVIEW_ALLOW" in _decisions()


@pytest.mark.asyncio
async def test_a_script_that_reaches_a_registered_send_waits_for_a_person() -> None:
    reviewer = _allow_reviewer()

    approved, denied, pending = await _evaluate_script_to_slack(registered=True, reviewer=reviewer)

    assert (len(approved), len(denied), len(pending)) == (0, 0, 1)
    reviewer.review.assert_not_called()
    assert "LLM_REVIEW_ALLOW" not in _decisions()
    extra_ctx = pending[0][4]
    assert extra_ctx is not None
    assert extra_ctx["socially_irreversible"] is True


@pytest.mark.asyncio
async def test_the_same_script_unregistered_is_released_by_the_reviewer() -> None:
    reviewer = _allow_reviewer()

    approved, denied, pending = await _evaluate_script_to_slack(registered=False, reviewer=reviewer)

    assert (len(approved), len(denied), len(pending)) == (1, 0, 0)
    reviewer.review.assert_awaited_once()
    assert "LLM_REVIEW_ALLOW" in _decisions()
