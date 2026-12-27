"""Characterization tests for the batch approval decision table.

Each test pins the observable classification (approved / denied / pending) for one
decision branch. They exist to keep the behaviour stable while the 1000-line
``evaluate_tool_batch`` function is split into smaller units.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from langchain_core.messages import ToolCall

from myrm_agent_harness.agent.middlewares.approval import (
    set_approval_session,
    set_approval_user_id,
    set_security_config,
    set_workspace_root,
)
from myrm_agent_harness.agent.middlewares.approval.batch_processor import evaluate_tool_batch
from myrm_agent_harness.agent.middlewares.approval.helpers import reset_denial_counter
from myrm_agent_harness.agent.security.audit import get_audit_entries, reset_audit_log
from myrm_agent_harness.agent.security.guards.taint_tracker import reset_taint_tracker
from myrm_agent_harness.agent.security.types import (
    PermissionAction,
    PermissionRule,
    SecurityConfig,
)


@pytest.fixture(autouse=True)
def _clean_state():
    reset_denial_counter()
    reset_taint_tracker()
    yield
    reset_denial_counter()
    reset_taint_tracker()


def _ask_config(*, yolo: bool = False) -> SecurityConfig:
    return SecurityConfig(
        ruleset=(PermissionRule("*", "*", PermissionAction.ASK),),
        yolo_mode_enabled=yolo,
    )


def _install_session(config: SecurityConfig) -> None:
    set_security_config(config)
    set_workspace_root("/tmp")
    set_approval_session("characterization-session")
    set_approval_user_id("user1")


def _operator_audit() -> list[tuple[str, str, str | None]]:
    return [(entry.tool_name, entry.decision, entry.tool_call_id) for entry in get_audit_entries()]


@pytest.mark.asyncio
async def test_yolo_denies_lone_operator_key_before_hitl() -> None:
    """YOLO must not auto-approve a printable operator used as a key name, and the audit keeps the refusal."""
    config = _ask_config(yolo=True)
    _install_session(config)
    reset_audit_log()
    calls: list[ToolCall] = [{"name": "desktop_vision_tool", "args": {"action": "key", "text": "+"}, "id": "c1"}]

    with patch(
        "myrm_agent_harness.agent.security.managed_policy_gates.yolo_allowed_for_model",
        return_value=True,
    ):
        approved, denied, pending = await evaluate_tool_batch(calls, config, False, "/tmp", "s", {})

    assert approved == []
    assert pending == []
    assert len(denied) == 1
    assert "Printable operators are not keyboard key names" in denied[0][2]
    assert _operator_audit() == [("desktop_vision_tool", "OPERATOR_AS_KEY_DENY", "c1")]


@pytest.mark.asyncio
async def test_staged_decision_denies_lone_operator_key_before_policy() -> None:
    """Without YOLO the staged decision refuses a printable operator key before any rule can allow it."""
    config = SecurityConfig(
        ruleset=(PermissionRule("*", "*", PermissionAction.ALLOW),),
        yolo_mode_enabled=False,
    )
    _install_session(config)
    reset_audit_log()
    calls: list[ToolCall] = [{"name": "desktop_vision_tool", "args": {"action": "key", "text": "+"}, "id": "c1"}]

    approved, denied, pending = await evaluate_tool_batch(calls, config, False, "/tmp", "s", {})

    assert approved == []
    assert pending == []
    assert len(denied) == 1
    assert "Printable operators are not keyboard key names" in denied[0][2]
    assert _operator_audit() == [("desktop_vision_tool", "OPERATOR_AS_KEY_DENY", "c1")]


@pytest.mark.asyncio
async def test_interactive_ask_yields_pending_not_approved() -> None:
    """A plain ASK rule without YOLO stays pending for the user."""
    config = _ask_config()
    _install_session(config)
    calls: list[ToolCall] = [{"name": "file_read_tool", "args": {"path": "/tmp/x"}, "id": "c1"}]

    approved, denied, pending = await evaluate_tool_batch(calls, config, False, "/tmp", "s", {})

    assert approved == []
    assert denied == []
    assert len(pending) == 1
    idx, call, permission_type, reason, _context = pending[0]
    assert idx == 0 and call is calls[0]
    assert permission_type
    assert reason == ""
