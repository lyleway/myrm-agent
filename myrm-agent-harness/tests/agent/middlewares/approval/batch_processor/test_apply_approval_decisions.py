"""Applying the person's answers: approve, edit, reject, allow-always and domain approval."""

import pytest
from langchain_core.messages import AIMessage, ToolCall

from myrm_agent_harness.agent.middlewares.approval import set_approval_user_id
from myrm_agent_harness.agent.middlewares.approval.batch_processor import apply_approval_decisions
from myrm_agent_harness.agent.security.types import PermissionAction, PermissionRule, SecurityConfig


class TestApplyApprovalDecisions:
    @pytest.mark.asyncio
    async def test_approve_with_allow_always(self):
        """Test approve decision with allowAlways=True saves to allowlist."""
        from myrm_agent_harness.agent.security.approval_flow import get_allowlist

        set_approval_user_id("user1")

        ai_msg = AIMessage(
            content="test",
            tool_calls=[
                ToolCall(
                    type="tool_call",
                    name="bash_code_execute_tool",
                    args={"command": "ls"},
                    id="c1",
                ),
            ],
        )

        decisions = [{"type": "approve", "extensions": {"allowAlways": True}}]
        pending = [(0, ai_msg.tool_calls[0], "code_interpreter", "ASK", None)]

        revised, messages, _guidance = await apply_approval_decisions(
            decisions,
            ai_msg,
            auto_denied=[],
            pending_approval=pending,
            interrupt_indices=[0],
            args_hashes={0: "hash123"},
        )

        assert len(revised) == 1
        assert len(messages) == 0

        allowlist = get_allowlist()
        assert allowlist.check("user1", "code_interpreter")

    @pytest.mark.asyncio
    async def test_approve_with_domain_hitl(self):
        """Test approve with allowDomain extension adds to runtime domains."""
        from myrm_agent_harness.agent.middlewares.approval.batch_processor import (
            _get_runtime_domains,
        )

        set_approval_user_id("user1")

        config = SecurityConfig(
            ruleset=(PermissionRule("browser_navigate_tool", "*", PermissionAction.ASK),),
            domain_hitl_enabled=True,
        )

        ai_msg = AIMessage(
            content="test",
            tool_calls=[
                ToolCall(
                    type="tool_call",
                    name="browser_navigate_tool",
                    args={"url": "https://api.new.com/page"},
                    id="c1",
                ),
            ],
        )

        decisions = [{"type": "approve", "extensions": {"allowDomain": True}}]
        pending = [(0, ai_msg.tool_calls[0], "browser_navigate", "Unknown domain", None)]

        revised, _messages, _guidance = await apply_approval_decisions(
            decisions,
            ai_msg,
            auto_denied=[],
            pending_approval=pending,
            interrupt_indices=[0],
            args_hashes={},
            config=config,
        )

        assert len(revised) == 1
        domains = _get_runtime_domains()
        assert "api.new.com" in domains

    @pytest.mark.asyncio
    async def test_edit_decision_with_new_args(self):
        """Test edit decision replaces tool_call args."""
        set_approval_user_id("user1")

        ai_msg = AIMessage(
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

        decisions = [{"type": "edit", "args": {"command": "ls"}, "extensions": {}}]
        pending = [(0, ai_msg.tool_calls[0], "code_interpreter", "ASK", None)]

        revised, _messages, _guidance = await apply_approval_decisions(
            decisions,
            ai_msg,
            auto_denied=[],
            pending_approval=pending,
            interrupt_indices=[0],
            args_hashes={},
        )

        assert len(revised) == 1
        assert revised[0]["args"] == {"command": "ls"}

    @pytest.mark.asyncio
    async def test_edit_decision_without_args(self):
        """Test edit decision without args passes through original."""
        set_approval_user_id("user1")

        ai_msg = AIMessage(
            content="test",
            tool_calls=[
                ToolCall(
                    type="tool_call",
                    name="bash_code_execute_tool",
                    args={"command": "ls"},
                    id="c1",
                ),
            ],
        )

        decisions = [{"type": "edit", "extensions": {}}]
        pending = [(0, ai_msg.tool_calls[0], "code_interpreter", "ASK", None)]

        revised, _messages, _guidance = await apply_approval_decisions(
            decisions,
            ai_msg,
            auto_denied=[],
            pending_approval=pending,
            interrupt_indices=[0],
            args_hashes={},
        )

        assert len(revised) == 1
        assert revised[0]["args"] == {"command": "ls"}

    @pytest.mark.asyncio
    async def test_edit_with_allow_always(self):
        """Test edit decision with allowAlways saves to allowlist."""
        from myrm_agent_harness.agent.security.approval_flow import get_allowlist

        set_approval_user_id("user1")

        ai_msg = AIMessage(
            content="test",
            tool_calls=[
                ToolCall(
                    type="tool_call",
                    name="bash_code_execute_tool",
                    args={"command": "ls"},
                    id="c1",
                ),
            ],
        )

        decisions = [
            {
                "type": "edit",
                "args": {"command": "ls -l"},
                "extensions": {"allowAlways": {"tool": True}},
            }
        ]
        pending = [(0, ai_msg.tool_calls[0], "code_interpreter", "ASK", None)]

        revised, _messages, _guidance = await apply_approval_decisions(
            decisions,
            ai_msg,
            auto_denied=[],
            pending_approval=pending,
            interrupt_indices=[0],
            args_hashes={0: "hash1"},
        )

        assert len(revised) == 1
        allowlist = get_allowlist()
        assert allowlist.check("user1", "code_interpreter", "bash_code_execute_tool")

    @pytest.mark.asyncio
    async def test_reject_decision(self):
        """Test reject decision creates error ToolMessage."""
        set_approval_user_id("user1")

        ai_msg = AIMessage(
            content="test",
            tool_calls=[
                ToolCall(
                    type="tool_call",
                    name="bash_code_execute_tool",
                    args={"command": "ls"},
                    id="c1",
                ),
            ],
        )

        decisions = [{"type": "reject", "feedback": "Not safe enough", "extensions": {}}]
        pending = [(0, ai_msg.tool_calls[0], "code_interpreter", "ASK", None)]

        revised, messages, _guidance = await apply_approval_decisions(
            decisions,
            ai_msg,
            auto_denied=[],
            pending_approval=pending,
            interrupt_indices=[0],
            args_hashes={},
        )

        assert len(revised) == 0
        assert len(messages) == 1
        assert "rejected by user" in messages[0].content.lower()
        assert "Not safe enough" in messages[0].content

    @pytest.mark.asyncio
    async def test_auto_denied_generates_error_message(self):
        """Test that auto-denied tools produce error ToolMessages."""
        set_approval_user_id("user1")

        ai_msg = AIMessage(
            content="test",
            tool_calls=[
                ToolCall(
                    type="tool_call",
                    name="bash_code_execute_tool",
                    args={"command": "ls"},
                    id="c1",
                ),
                ToolCall(type="tool_call", name="safe_tool", args={}, id="c2"),
            ],
        )

        auto_denied = [(0, ai_msg.tool_calls[0], " Denied by policy")]

        revised, messages, _guidance = await apply_approval_decisions(
            decisions=[],
            last_ai_msg=ai_msg,
            auto_denied=auto_denied,
            pending_approval=[],
            interrupt_indices=[],
            args_hashes={},
        )

        assert len(revised) == 1  # safe_tool passes through
        assert revised[0]["name"] == "safe_tool"
        assert len(messages) == 1
        assert messages[0].status == "error"

    @pytest.mark.asyncio
    async def test_ptc_tool_name_used_for_allowlist(self):
        """Test that PTC rewritten tool name is used for allowlist storage."""
        from myrm_agent_harness.agent.security.approval_flow import get_allowlist

        set_approval_user_id("user1")

        ai_msg = AIMessage(
            content="test",
            tool_calls=[
                ToolCall(
                    type="tool_call",
                    name="bash_code_execute_tool",
                    args={"command": "ptc_script"},
                    id="c1",
                ),
            ],
        )

        decisions = [{"type": "approve", "extensions": {"allowAlways": {"tool": True}}}]
        pending = [
            (
                0,
                ai_msg.tool_calls[0],
                "code_interpreter",
                "ASK",
                {"ptc_tool_name_full": "ptc:filesystem.read_file"},
            )
        ]

        _revised, _messages, _guidance = await apply_approval_decisions(
            decisions,
            ai_msg,
            auto_denied=[],
            pending_approval=pending,
            interrupt_indices=[0],
            args_hashes={0: "abc"},
        )

        allowlist = get_allowlist()
        assert allowlist.check("user1", "code_interpreter", "ptc:filesystem.read_file")
        assert not allowlist.check("user1", "code_interpreter", "bash_code_execute_tool")
