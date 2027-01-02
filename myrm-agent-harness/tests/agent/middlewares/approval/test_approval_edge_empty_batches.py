"""Approval middleware edge cases: batches that need no approval, all-denied batches, and query bypass."""

import pytest
from langchain_core.messages import AIMessage, ToolCall

from myrm_agent_harness.agent.middlewares.approval import (
    ToolApprovalMiddleware,
    set_approval_session,
    set_approval_user_id,
    set_security_config,
    set_workspace_root,
)
from myrm_agent_harness.agent.security.approval_flow import AllowlistEntry
from myrm_agent_harness.agent.security.types import (
    PermissionAction,
    PermissionRule,
    SecurityConfig,
)

from ._approval_edge_support import (
    MockRuntime,
    _isolation,  # noqa: F401  (autouse fixture)
)


@pytest.mark.asyncio
async def test_empty_config_no_approval():
    """Test that middleware returns None when no security config set."""
    set_security_config(None)

    middleware = ToolApprovalMiddleware()

    state = {
        "messages": [
            AIMessage(
                content="Test.",
                tool_calls=[
                    ToolCall(
                        type="tool_call",
                        name="bash_code_execute_tool",
                        args={"command": "ls"},
                        id="call_1",
                    ),
                ],
            )
        ]
    }

    result = await middleware.aafter_model(state, MockRuntime())

    assert result is None, "Should return None when config is None"


@pytest.mark.asyncio
async def test_empty_messages_no_approval():
    """Test that middleware returns None when messages list is empty."""
    config = SecurityConfig(ruleset=(PermissionRule("*", "*", PermissionAction.ASK)))
    set_security_config(config)
    set_workspace_root("/tmp")
    set_approval_session("test-session")
    set_approval_user_id("user123")

    middleware = ToolApprovalMiddleware()

    state = {"messages": []}

    result = await middleware.aafter_model(state, MockRuntime())

    assert result is None, "Should return None when messages is empty"


@pytest.mark.asyncio
async def test_all_auto_denied_branch(monkeypatch):
    """Test that when all tools are auto-denied, tool_calls are revised correctly."""
    config = SecurityConfig(
        ruleset=(
            PermissionRule("code_interpreter", "*", PermissionAction.DENY),
            PermissionRule("web_search_tool", "*", PermissionAction.DENY),
        )
    )
    set_security_config(config)
    set_workspace_root("/tmp")
    set_approval_session("test-session")
    set_approval_user_id("user123")

    def mock_interrupt(payload):
        raise RuntimeError("Should not call interrupt when all tools auto-denied")

    monkeypatch.setattr(
        "myrm_agent_harness.agent.middlewares.approval.middleware.interrupt",
        mock_interrupt,
    )

    middleware = ToolApprovalMiddleware()

    state = {
        "messages": [
            AIMessage(
                content="Multiple tools.",
                tool_calls=[
                    ToolCall(
                        type="tool_call",
                        name="bash_code_execute_tool",
                        args={"command": "ls"},
                        id="call_1",
                    ),
                    ToolCall(
                        type="tool_call",
                        name="web_search_tool",
                        args={"query": "test"},
                        id="call_2",
                    ),
                ],
            )
        ]
    }

    result = await middleware.aafter_model(state, MockRuntime())

    assert result is not None
    messages = result["messages"]
    tool_messages = list(messages)
    assert [msg.tool_call_id for msg in tool_messages] == ["call_1", "call_2"], "every denied call is answered"
    assert len(state["messages"][0].tool_calls) == 2, "the denied calls stay in the AI message"


@pytest.mark.asyncio
async def test_allowlist_query_bypasses_ask_for_file_write():
    """Verify that a file_write_tool in allowlist gets auto-approved without interrupt.

    Uses file_write_tool (permission type: file_write, not affected by risk classifier)
    to test the actual allowlist query path in evaluate_tool_batch.
    """
    config = SecurityConfig(ruleset=(PermissionRule("file_write", "*", PermissionAction.ASK),))
    set_security_config(config)
    set_workspace_root("/tmp")
    set_approval_session("test-session")
    set_approval_user_id("testuser")

    from myrm_agent_harness.agent.security.approval_flow import get_allowlist

    allowlist = get_allowlist()
    await allowlist.add(
        "testuser",
        AllowlistEntry(permission="file_write", tool_name=None, tool_args_hash=None),
    )

    middleware = ToolApprovalMiddleware()

    state = {
        "messages": [
            AIMessage(
                content="Write file.",
                tool_calls=[
                    ToolCall(
                        type="tool_call",
                        name="file_write_tool",
                        args={"path": "/tmp/test.txt", "content": "hello"},
                        id="call_fw",
                    ),
                ],
            )
        ]
    }

    result = await middleware.aafter_model(state, MockRuntime())

    assert result is None, "file_write_tool in allowlist should auto-approve, no interrupt"
