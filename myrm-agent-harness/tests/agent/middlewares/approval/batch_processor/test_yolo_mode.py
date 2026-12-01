"""YOLO mode: auto-approval, timeout expiry and the destructive floor."""

import time
from unittest.mock import patch

import pytest
from langchain_core.messages import AIMessage, ToolCall

from myrm_agent_harness.agent.middlewares.approval import (
    ToolApprovalMiddleware,
    set_approval_session,
    set_approval_user_id,
    set_security_config,
    set_workspace_root,
)
from myrm_agent_harness.agent.middlewares.approval.batch_processor import evaluate_tool_batch
from myrm_agent_harness.agent.security.types import PermissionAction, PermissionRule, SecurityConfig


class MockRuntime:
    pass


class TestYOLOMode:
    @pytest.mark.asyncio
    async def test_yolo_mode_auto_approves_all(self):
        config = SecurityConfig(
            ruleset=(PermissionRule("*", "*", PermissionAction.ASK),),
            yolo_mode_enabled=True,
        )
        set_security_config(config)
        set_workspace_root("/tmp")
        set_approval_session("test-session")
        set_approval_user_id("user1")

        middleware = ToolApprovalMiddleware()
        state = {
            "messages": [
                AIMessage(
                    content="test",
                    tool_calls=[
                        ToolCall(
                            type="tool_call",
                            name="bash_code_execute_tool",
                            args={"command": "echo hello"},
                            id="c1",
                        ),
                    ],
                )
            ]
        }

        result = await middleware.aafter_model(state, MockRuntime())
        assert result is None, "YOLO mode should auto-approve"

    @pytest.mark.asyncio
    async def test_yolo_mode_still_blocks_irreversible_destructive(self):
        """Irreversible destructive work is immune to YOLO auto-approval."""
        config = SecurityConfig(
            ruleset=(PermissionRule("*", "*", PermissionAction.ASK),),
            yolo_mode_enabled=True,
        )
        set_security_config(config)
        set_workspace_root("/tmp")
        set_approval_session("test-session")
        set_approval_user_id("user1")

        middleware = ToolApprovalMiddleware()
        state = {
            "messages": [
                AIMessage(
                    content="test",
                    tool_calls=[
                        ToolCall(
                            type="tool_call",
                            name="bash_code_execute_tool",
                            args={"command": "rm -rf /"},
                            id="c1",
                        ),
                    ],
                )
            ]
        }

        # interrupt() needs a LangGraph runnable context, which this direct
        # middleware call does not provide.
        with patch("myrm_agent_harness.agent.middlewares.approval.middleware.interrupt") as mock_interrupt:
            mock_interrupt.return_value = {"decisions": [{"tool_call_id": "c1", "action": "reject"}]}
            await middleware.aafter_model(state, MockRuntime())

        assert mock_interrupt.called, "Irreversible destructive calls must still ask the user"

    @pytest.mark.asyncio
    async def test_yolo_mode_with_timeout_still_active(self):
        config = SecurityConfig(
            ruleset=(PermissionRule("file_write", "*", PermissionAction.ASK),),
            yolo_mode_enabled=True,
            yolo_mode_timeout=300,
            yolo_mode_enabled_at=time.time() - 10,
        )

        tool_calls = [
            ToolCall(
                type="tool_call",
                name="file_write_tool",
                args={"path": "/tmp/x", "content": "y"},
                id="c1",
            ),
        ]

        approved, _denied, pending = await evaluate_tool_batch(
            tool_calls,
            config,
            is_cron=False,
            workspace_root="/tmp",
            session_key="s",
            args_hashes={},
        )

        assert len(approved) == 1, "Active YOLO with timeout should auto-approve"
        assert len(pending) == 0

    @pytest.mark.asyncio
    async def test_yolo_mode_expired(self):
        """When YOLO timeout expires, falls through to normal evaluation."""
        config = SecurityConfig(
            ruleset=(PermissionRule("file_write", "*", PermissionAction.ASK),),
            yolo_mode_enabled=True,
            yolo_mode_timeout=1,
            yolo_mode_enabled_at=time.time() - 10,
        )

        tool_calls = [
            ToolCall(
                type="tool_call",
                name="file_write_tool",
                args={"path": "/tmp/x", "content": "y"},
                id="c1",
            ),
        ]

        approved, _denied, pending = await evaluate_tool_batch(
            tool_calls,
            config,
            is_cron=False,
            workspace_root="/tmp",
            session_key="s",
            args_hashes={},
        )

        assert len(approved) == 0, "Expired YOLO should not auto-approve file_write"
        assert len(pending) == 1, "Should fall through to pending approval"

    @pytest.mark.asyncio
    async def test_yolo_mode_respects_deny_rules(self):
        """YOLO mode must NOT bypass DENY rules — 'deny always wins'."""
        config = SecurityConfig(
            ruleset=(
                PermissionRule("code_interpreter", "*", PermissionAction.DENY),
                PermissionRule("file_write", "*", PermissionAction.ASK),
            ),
            yolo_mode_enabled=True,
        )

        tool_calls = [
            ToolCall(
                type="tool_call",
                name="bash_code_execute_tool",
                args={"command": "rm -rf /"},
                id="c1",
            ),
            ToolCall(
                type="tool_call",
                name="file_write_tool",
                args={"path": "/tmp/x", "content": "y"},
                id="c2",
            ),
        ]

        approved, denied, pending = await evaluate_tool_batch(
            tool_calls,
            config,
            is_cron=False,
            workspace_root="/tmp",
            session_key="s",
            args_hashes={},
        )

        assert len(denied) == 1, "DENY rule must block even under YOLO"
        assert denied[0][0] == 0, "First tool (shell_exec) should be denied"
        assert len(approved) == 1, "Non-DENY tool should still be auto-approved under YOLO"
        assert approved[0][0] == 1, "Second tool (file_write) should be approved"
        assert len(pending) == 0, "No tools should be pending under active YOLO"

    @pytest.mark.asyncio
    async def test_yolo_mode_denies_all_when_all_denied(self):
        """When all tools are DENY, YOLO mode should deny all matching tools."""
        config = SecurityConfig(
            ruleset=(PermissionRule("code_interpreter", "*", PermissionAction.DENY),),
            yolo_mode_enabled=True,
        )

        tool_calls = [
            ToolCall(
                type="tool_call",
                name="bash_code_execute_tool",
                args={"command": "ls"},
                id="c1",
            ),
            ToolCall(
                type="tool_call",
                name="bash_code_execute_tool",
                args={"command": "cat /etc/passwd"},
                id="c2",
            ),
        ]

        approved, denied, pending = await evaluate_tool_batch(
            tool_calls,
            config,
            is_cron=False,
            workspace_root="/tmp",
            session_key="s",
            args_hashes={},
        )

        assert len(approved) == 0, "No shell tools should be approved when shell_exec is DENY"
        assert len(denied) == 2, "All shell tools should be denied"
        assert len(pending) == 0

    @pytest.mark.asyncio
    async def test_yolo_deny_reason_format_consistency(self):
        """YOLO DENY should produce the same reason format as normal DENY path."""
        config = SecurityConfig(
            ruleset=(PermissionRule("code_interpreter", "*", PermissionAction.DENY),),
            yolo_mode_enabled=True,
        )

        tool_calls = [
            ToolCall(
                type="tool_call",
                name="bash_code_execute_tool",
                args={"command": "ls"},
                id="c1",
            ),
        ]

        _approved, denied, _pending = await evaluate_tool_batch(
            tool_calls,
            config,
            is_cron=False,
            workspace_root="/tmp",
            session_key="s",
            args_hashes={},
        )

        assert len(denied) == 1
        reason_str = denied[0][2]
        assert reason_str.startswith("Tool execution denied by security policy:"), (
            f"YOLO DENY reason should have consistent prefix, got: {reason_str}"
        )

    @pytest.mark.asyncio
    async def test_yolo_capability_fence_deny(self):
        """YOLO mode cannot bypass capability fence (tool not in granted capabilities)."""
        from myrm_agent_harness.agent.security.types import Capability

        config = SecurityConfig(
            capabilities=(Capability("file_read", "*"), Capability("file_write", "*")),
            ruleset=(PermissionRule("*", "*", PermissionAction.ALLOW),),
            yolo_mode_enabled=True,
        )

        tool_calls = [
            ToolCall(
                type="tool_call",
                name="bash_code_execute_tool",
                args={"command": "ls"},
                id="c1",
            ),
            ToolCall(
                type="tool_call",
                name="file_read_tool",
                args={"path": "/tmp/x"},
                id="c2",
            ),
        ]

        approved, denied, _pending = await evaluate_tool_batch(
            tool_calls,
            config,
            is_cron=False,
            workspace_root="/tmp",
            session_key="s",
            args_hashes={},
        )

        assert len(denied) == 1, "shell_exec not in capabilities should be denied"
        assert denied[0][0] == 0, "First tool (bash_tool/shell_exec) should be denied by capability fence"
        assert len(approved) == 1, "file_read in capabilities should be approved"
        assert approved[0][0] == 1
