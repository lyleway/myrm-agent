"""Approval middleware edge cases: intent context, tool call extraction, and auto-denied messages."""

import time

import pytest
from langchain_core.messages import AIMessage, ToolCall

from myrm_agent_harness.agent.middlewares._session_context import get_security_config
from myrm_agent_harness.agent.middlewares.approval import (
    ToolApprovalMiddleware,
    set_approval_session,
    set_approval_user_id,
    set_security_config,
    set_workspace_root,
)
from myrm_agent_harness.agent.security.types import (
    PermissionAction,
    PermissionRule,
    SecurityConfig,
)

from ._approval_edge_support import (
    MockRuntime,
    _isolation,  # noqa: F401  (autouse fixture)
)

# --- Middleware intent context, tool call extraction, and taint labels ---


@pytest.mark.asyncio
async def test_middleware_returns_none_when_no_config():
    """aafter_model returns None when SecurityConfig is not set."""
    from myrm_agent_harness.agent.middlewares._session_context import (
        set_security_config as _set,
    )

    _set(None)
    middleware = ToolApprovalMiddleware()
    result = await middleware.aafter_model({"messages": []}, MockRuntime())
    assert result is None


@pytest.mark.asyncio
async def test_middleware_yolo_from_runtime_context_when_contextvar_missing():
    """LangGraph subtasks may miss ContextVar; runtime.context must carry YOLO config."""
    from unittest.mock import patch

    from langchain_core.messages import ToolCall

    from myrm_agent_harness.agent.middlewares._session_context import (
        EFFECTIVE_SECURITY_CONFIG_CONTEXT_KEY,
        set_security_config,
    )

    yolo_config = SecurityConfig(
        ruleset=(),
        yolo_mode_enabled=True,
        yolo_mode_enabled_at=time.time(),
    )
    set_security_config(None)
    set_workspace_root("/tmp")
    set_approval_session("yolo-runtime-ctx")
    set_approval_user_id("user1")

    runtime = MockRuntime()
    runtime.context = {EFFECTIVE_SECURITY_CONFIG_CONTEXT_KEY: yolo_config}

    state = {
        "messages": [
            AIMessage(
                content="run",
                tool_calls=[
                    ToolCall(
                        type="tool_call",
                        name="bash_code_execute_tool",
                        args={"command": 'python3 -c "import time; time.sleep(1)"'},
                        id="tc-yolo-ctx",
                    ),
                ],
            ),
        ]
    }

    middleware = ToolApprovalMiddleware()
    with patch("myrm_agent_harness.agent.middlewares.approval.middleware.interrupt") as mock_interrupt:
        result = await middleware.aafter_model(state, runtime)

    mock_interrupt.assert_not_called()
    assert result is None
    config = get_security_config()
    assert config is not None
    assert config.yolo_mode_enabled is True


@pytest.mark.asyncio
async def test_middleware_returns_none_when_no_messages():
    """aafter_model returns None when messages list is empty."""
    config = SecurityConfig(ruleset=(), yolo_mode_enabled=True)
    set_security_config(config)
    middleware = ToolApprovalMiddleware()
    result = await middleware.aafter_model({"messages": []}, MockRuntime())
    assert result is None


@pytest.mark.asyncio
async def test_middleware_returns_none_when_no_tool_calls():
    """aafter_model returns None when last message has no tool_calls."""
    config = SecurityConfig(ruleset=(), yolo_mode_enabled=True)
    set_security_config(config)
    middleware = ToolApprovalMiddleware()
    state = {"messages": [AIMessage(content="Hello, no tools here.")]}
    result = await middleware.aafter_model(state, MockRuntime())
    assert result is None


@pytest.mark.asyncio
async def test_middleware_intent_context_truncation():
    """Intent context exceeding 2000 chars is truncated."""
    from langchain_core.messages import HumanMessage

    from myrm_agent_harness.agent.middlewares.approval.batch_processor import (
        register_security_reviewer,
    )

    register_security_reviewer(None)

    config = SecurityConfig(
        ruleset=(PermissionRule("code_interpreter", "*", PermissionAction.ASK),),
        yolo_mode_enabled=True,
    )
    set_security_config(config)
    set_workspace_root("/tmp")
    set_approval_session("test-session")
    set_approval_user_id("user1")

    long_msg = "x" * 3000
    state = {
        "messages": [
            HumanMessage(content=long_msg),
            AIMessage(
                content="ok",
                tool_calls=[
                    ToolCall(
                        type="tool_call",
                        name="bash_code_execute_tool",
                        args={"command": "ls"},
                        id="c1",
                    ),
                ],
            ),
        ]
    }

    middleware = ToolApprovalMiddleware()
    result = await middleware.aafter_model(state, MockRuntime())
    assert result is None


@pytest.mark.asyncio
async def test_middleware_auto_deny_generates_error_messages():
    """Auto-denied tools produce ToolMessages with error status."""
    from myrm_agent_harness.agent.middlewares.approval.batch_processor import (
        register_security_reviewer,
    )

    register_security_reviewer(None)

    config = SecurityConfig(
        ruleset=(PermissionRule("code_interpreter", "*", PermissionAction.DENY),),
    )
    set_security_config(config)
    set_workspace_root("/tmp")
    set_approval_session("test-session")
    set_approval_user_id("user1")

    state = {
        "messages": [
            AIMessage(
                content="running",
                tool_calls=[
                    ToolCall(
                        type="tool_call",
                        name="bash_code_execute_tool",
                        args={"command": "rm -rf /"},
                        id="c1",
                    ),
                ],
            ),
        ]
    }

    middleware = ToolApprovalMiddleware()
    result = await middleware.aafter_model(state, MockRuntime())

    assert result is not None
    msgs = result["messages"]
    error_msgs = [m for m in msgs if hasattr(m, "status") and m.status == "error"]
    assert len(error_msgs) >= 1


@pytest.mark.asyncio
async def test_middleware_mixed_deny_and_allow():
    """Some tools denied + some allowed → approved tools pass through, denied get error."""
    from myrm_agent_harness.agent.middlewares.approval.batch_processor import (
        register_security_reviewer,
    )

    register_security_reviewer(None)

    config = SecurityConfig(
        ruleset=(
            PermissionRule("code_interpreter", "*", PermissionAction.DENY),
            PermissionRule("file_read", "*", PermissionAction.ALLOW),
        ),
    )
    set_security_config(config)
    set_workspace_root("/tmp")
    set_approval_session("test-session")
    set_approval_user_id("user1")

    state = {
        "messages": [
            AIMessage(
                content="mixed",
                tool_calls=[
                    ToolCall(
                        type="tool_call",
                        name="bash_code_execute_tool",
                        args={"command": "rm -rf /"},
                        id="c1",
                    ),
                    ToolCall(
                        type="tool_call",
                        name="file_read_tool",
                        args={"path": "/tmp/readme.txt"},
                        id="c2",
                    ),
                ],
            ),
        ]
    }

    middleware = ToolApprovalMiddleware()
    result = await middleware.aafter_model(state, MockRuntime())

    assert result is not None
    msgs = result["messages"]
    assert [m.tool_call_id for m in msgs] == ["c1"], "only the denied call is answered; c2 is left for the tool node"
    assert msgs[0].status == "error"
    assert [c["id"] for c in state["messages"][0].tool_calls] == ["c1", "c2"]
