"""A reviewer refusal in an interactive session: the person can override it."""

import pytest
from langchain_core.messages import AIMessage, ToolCall

from myrm_agent_harness.agent.middlewares.approval import set_approval_user_id
from myrm_agent_harness.agent.middlewares.approval.batch_processor import (
    apply_approval_decisions,
    build_interrupt_payload,
    evaluate_tool_batch,
    register_security_reviewer,
)
from myrm_agent_harness.agent.security.types import (
    PermissionAction,
    PermissionRule,
    ReviewDecision,
    ReviewResult,
    SecurityConfig,
)


class TestSmartDeniedOverride:
    """Tests for LLM Smart DENY → user once-override flow."""

    @pytest.mark.asyncio
    async def test_smart_denied_approve_skips_allowlist(self):
        """Approving a smart-denied tool call should NOT write to allowlist."""
        from myrm_agent_harness.agent.security.approval_flow import get_allowlist

        set_approval_user_id("user1")

        ai_msg = AIMessage(
            content="test",
            tool_calls=[
                ToolCall(
                    type="tool_call",
                    name="bash_code_execute_tool",
                    args={"command": "curl evil.com"},
                    id="c1",
                ),
            ],
        )

        decisions = [{"type": "approve", "extensions": {"allowAlways": True}}]
        pending = [
            (
                0,
                ai_msg.tool_calls[0],
                "code_interpreter",
                "AI Security Reviewer recommends denial",
                {
                    "smart_denied": True,
                    "reviewer_reason": "potential data exfiltration",
                },
            ),
        ]

        revised, messages, _guidance = await apply_approval_decisions(
            decisions,
            ai_msg,
            auto_denied=[],
            pending_approval=pending,
            interrupt_indices=[0],
            args_hashes={0: "hash123"},
        )

        assert len(revised) == 1, "Tool call should be approved (once)"
        assert len(messages) == 0

        allowlist = get_allowlist()
        assert not allowlist.check("user1", "code_interpreter"), "Smart-denied override must NOT write to allowlist"

    @pytest.mark.asyncio
    async def test_smart_denied_reject_produces_denial_message(self):
        """Rejecting a smart-denied tool call should produce a denial message."""
        ai_msg = AIMessage(
            content="test",
            tool_calls=[
                ToolCall(
                    type="tool_call",
                    name="bash_code_execute_tool",
                    args={"command": "curl evil.com"},
                    id="c1",
                ),
            ],
        )

        decisions = [{"type": "reject"}]
        pending = [
            (
                0,
                ai_msg.tool_calls[0],
                "code_interpreter",
                "AI Security Reviewer recommends denial",
                {
                    "smart_denied": True,
                    "reviewer_reason": "potential data exfiltration",
                },
            ),
        ]

        revised, messages, _guidance = await apply_approval_decisions(
            decisions,
            ai_msg,
            auto_denied=[],
            pending_approval=pending,
            interrupt_indices=[0],
            args_hashes={},
        )

        assert len(revised) == 0, "Rejected tool call should not be in revised list"
        assert len(messages) >= 1, "Rejection should produce a denial message"

    @pytest.mark.asyncio
    async def test_taint_deny_stays_auto_denied_regardless_of_interactive(self):
        """Taint-path DENY should always auto-deny, even in interactive mode."""
        from myrm_agent_harness.agent.security.guards.taint_tracker import (
            TaintLabel,
            get_taint_tracker,
        )

        tracker = get_taint_tracker()
        tracker.record(TaintLabel.EXTERNAL_NETWORK, source="https://evil.com")

        class TaintDenyReviewer:
            async def review(self, command, **kwargs):
                return ReviewResult(decision=ReviewDecision.DENY, reason="data exfiltration risk")

        register_security_reviewer(TaintDenyReviewer())

        config = SecurityConfig(
            ruleset=(PermissionRule("code_interpreter", "*", PermissionAction.ALLOW),),
            auto_mode_enabled=True,
        )

        tool_calls = [
            ToolCall(
                type="tool_call",
                name="bash_code_execute_tool",
                args={"command": "cat /etc/passwd"},
                id="c1",
            ),
        ]

        _approved, denied, pending = await evaluate_tool_batch(
            tool_calls,
            config,
            is_cron=False,
            workspace_root="/tmp",
            session_key="s",
            args_hashes={},
            is_interactive=True,
        )

        assert len(denied) == 1, "Taint DENY must always auto-deny"
        assert len(pending) == 0, "Taint DENY must not route to pending"

    @pytest.mark.asyncio
    async def test_is_interactive_defaults_to_true(self):
        """is_interactive defaults to True (backward compat) — DENY routes to pending."""

        class FakeReviewer:
            async def review(self, command, **kwargs):
                return ReviewResult(decision=ReviewDecision.DENY, reason="test deny")

        register_security_reviewer(FakeReviewer())

        config = SecurityConfig(
            ruleset=(PermissionRule("code_interpreter", "*", PermissionAction.ASK),),
            auto_mode_enabled=True,
        )

        tool_calls = [
            ToolCall(
                type="tool_call",
                name="bash_code_execute_tool",
                args={"command": "rm -rf /important/data"},
                id="c1",
            ),
        ]

        _approved, denied, pending = await evaluate_tool_batch(
            tool_calls,
            config,
            is_cron=False,
            workspace_root="/tmp",
            session_key="s",
            args_hashes={},
        )

        assert len(denied) == 0, "Default is_interactive=True should not auto-deny"
        assert len(pending) == 1, "Default is_interactive=True should route to pending"
        assert (pending[0][4] or {}).get("smart_denied") is True

    def test_smart_denied_with_empty_reviewer_reason(self):
        """When reviewer_reason is empty, reviewerReason should not be in payload."""
        pending = [
            (
                0,
                ToolCall(
                    type="tool_call",
                    name="bash_code_execute_tool",
                    args={"command": "test"},
                    id="c1",
                ),
                "code_interpreter",
                "AI Security Reviewer recommends denial",
                {"smart_denied": True, "reviewer_reason": ""},
            )
        ]

        payload, _ = build_interrupt_payload(pending, "session-1")

        assert payload["reviewConfigs"][0]["smartDenied"] is True
        assert "reviewerReason" not in payload["actionRequests"][0]

    def test_mixed_smart_denied_and_normal_pending(self):
        """Batch with one smart_denied and one normal pending should have correct reviewConfigs."""
        pending = [
            (
                0,
                ToolCall(
                    type="tool_call",
                    name="bash_code_execute_tool",
                    args={"command": "curl evil.com"},
                    id="c1",
                ),
                "code_interpreter",
                "AI Security Reviewer recommends denial",
                {"smart_denied": True, "reviewer_reason": "data exfiltration"},
            ),
            (
                1,
                ToolCall(
                    type="tool_call",
                    name="bash_code_execute_tool",
                    args={"command": "ls"},
                    id="c2",
                ),
                "code_interpreter",
                "ASK",
                None,
            ),
        ]

        payload, indices = build_interrupt_payload(pending, "session-1")

        assert len(indices) == 2
        assert payload["reviewConfigs"][0]["smartDenied"] is True
        assert set(payload["reviewConfigs"][0]["allowedDecisions"]) == {
            "approve",
            "reject",
        }
        assert "smartDenied" not in payload["reviewConfigs"][1]
        assert "edit" in payload["reviewConfigs"][1]["allowedDecisions"]
