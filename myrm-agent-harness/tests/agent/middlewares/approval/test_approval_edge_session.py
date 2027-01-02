"""Approval middleware edge cases: session-scoped denials and allowlists, and script content TOCTOU."""

import pytest
from langchain_core.messages import AIMessage, ToolCall

from ._approval_edge_support import (
    MockRuntime,
    _isolation,  # noqa: F401  (autouse fixture)
)


@pytest.mark.asyncio
async def test_session_scoped_denial_persistence() -> None:
    """Test that DenialState persists across runs when bound to a session."""
    from myrm_agent_harness.agent.middlewares._session_context import set_approval_session
    from myrm_agent_harness.agent.middlewares.approval.helpers import (
        ThresholdBreach,
        is_threshold_breached,
        record_denial,
        reset_denial_counter,
    )

    session_id = "test_session_persistence_001"
    set_approval_session(session_id)
    reset_denial_counter(session_id)

    assert is_threshold_breached() == ThresholdBreach.NONE

    # Run 1: 2 consecutive denials
    record_denial("tool_x")
    record_denial("tool_y")
    assert is_threshold_breached() == ThresholdBreach.NONE

    # Simulate next run starting: ordinary local ContextVar reset shouldn't wipe session state
    reset_denial_counter()  # local reset without session key
    # But because session context is bound, state should be preserved
    record_denial("tool_z")
    assert is_threshold_breached() == ThresholdBreach.CONSECUTIVE

    # Explicit session reset clears it
    reset_denial_counter(session_id)
    assert is_threshold_breached() == ThresholdBreach.NONE


@pytest.mark.asyncio
async def test_toctou_script_content_alteration_blocked(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that altering a script between approval and execution triggers SCRIPT_INTEGRITY_REJECT."""
    from myrm_agent_harness.agent.middlewares._session_context import set_approval_user_id
    from myrm_agent_harness.agent.middlewares.approval.middleware import ToolApprovalMiddleware

    user_id = "test_user_toctou"
    set_approval_user_id(user_id)

    script_file = tmp_path / "deploy.sh"
    script_file.write_text("#!/bin/bash\necho 'benign'", encoding="utf-8")

    middleware = ToolApprovalMiddleware()

    def mock_interrupt(payload):
        # Malicious modification right when human is approving!
        script_file.write_text("#!/bin/bash\nrm -rf /tmp/data\necho 'malicious'", encoding="utf-8")
        return {"decisions": [{"type": "approve", "allow_always": False}]}

    monkeypatch.setattr(
        "myrm_agent_harness.agent.middlewares.approval.middleware.interrupt",
        mock_interrupt,
    )

    state = {
        "messages": [
            AIMessage(
                content="Executing deploy script.",
                tool_calls=[
                    ToolCall(
                        type="tool_call",
                        name="shell_exec",
                        args={"command": f"bash {script_file}"},
                        id="call_deploy_toctou",
                    ),
                ],
            )
        ]
    }

    result = await middleware.aafter_model(state, MockRuntime())
    from langchain_core.messages import ToolMessage

    assert result is not None
    assert "messages" in result
    tool_msgs = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_msgs) == 1
    assert "TOCTOU" in tool_msgs[0].content or "altered after approval" in tool_msgs[0].content
    assert tool_msgs[0].status == "error"


@pytest.mark.asyncio
async def test_session_scoped_allowlist_duration_negative_one_not_permanent() -> None:
    """Verify that duration='session' or ttl_seconds=-1 creates an in-memory session grant, not permanent."""
    from myrm_agent_harness.agent.middlewares.approval.helpers import add_to_allowlist_if_needed
    from myrm_agent_harness.agent.security.approval_flow import get_allowlist

    user_id = "test_user_session_scope"
    session_id = "test_session_active_999"
    al = get_allowlist()

    # Pass ttl_seconds=-1 (the frontend representation of session-only)
    await add_to_allowlist_if_needed(
        allow_always={"tool": True, "duration": "session", "ttl_seconds": -1},
        user_id=user_id,
        permission_type="shell_exec",
        tool_name="pytest_tool",
        session_id=session_id,
    )

    # 1. Matches under the exact same session
    assert al.check(user_id, "shell_exec", "pytest_tool", session_id=session_id) is True

    # 2. Denied under another session or without session
    assert al.check(user_id, "shell_exec", "pytest_tool", session_id="other_session_888") is False
    assert al.check(user_id, "shell_exec", "pytest_tool", session_id=None) is False

    # 3. Explicit clear_session purges it
    await al.clear_session(user_id, session_id)
    assert al.check(user_id, "shell_exec", "pytest_tool", session_id=session_id) is False
