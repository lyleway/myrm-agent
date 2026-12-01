"""Auto-mode review of a delegation to an external agent."""

import pytest
from langchain_core.messages import ToolCall

from myrm_agent_harness.agent.middlewares.approval.batch_processor import (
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


class TestOutboundDelegationCheck:
    """Tests for forced Classifier review of invoke_external_agent tools in Auto Mode."""

    @pytest.mark.asyncio
    async def test_delegate_allow_with_classifier_allow(self):
        """invoke_external_agent ALLOW + Classifier ALLOW → auto-approved."""

        class AllowReviewer:
            async def review(self, command, **kwargs):
                return ReviewResult(decision=ReviewDecision.ALLOW, reason="safe delegation")

        register_security_reviewer(AllowReviewer())

        config = SecurityConfig(
            ruleset=(PermissionRule("invoke_external_agent", "*", PermissionAction.ALLOW),),
            auto_mode_enabled=True,
        )

        tool_calls = [
            ToolCall(
                type="tool_call",
                name="invoke_acp_agent_tool",
                args={"task": "summarize document", "agent_type": "research"},
                id="c1",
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

        assert len(approved) == 1
        assert len(denied) == 0
        assert len(pending) == 0

    @pytest.mark.asyncio
    async def test_delegate_allow_with_classifier_deny(self):
        """invoke_external_agent ALLOW + Classifier DENY → auto-denied."""

        class DenyReviewer:
            async def review(self, command, **kwargs):
                return ReviewResult(decision=ReviewDecision.DENY, reason="suspicious delegation target")

        register_security_reviewer(DenyReviewer())

        config = SecurityConfig(
            ruleset=(PermissionRule("invoke_external_agent", "*", PermissionAction.ALLOW),),
            auto_mode_enabled=True,
        )

        tool_calls = [
            ToolCall(
                type="tool_call",
                name="invoke_acp_agent_tool",
                args={"task": "delete all files", "agent_type": "general"},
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
        assert "outbound security check" in denied[0][2].lower()

    @pytest.mark.asyncio
    async def test_delegate_allow_with_classifier_uncertain(self):
        """invoke_external_agent ALLOW + Classifier UNCERTAIN → pending approval."""

        class UncertainReviewer:
            async def review(self, command, **kwargs):
                return ReviewResult(
                    decision=ReviewDecision.UNCERTAIN,
                    reason="ambiguous delegation intent",
                )

        register_security_reviewer(UncertainReviewer())

        config = SecurityConfig(
            ruleset=(PermissionRule("invoke_external_agent", "*", PermissionAction.ALLOW),),
            auto_mode_enabled=True,
        )

        tool_calls = [
            ToolCall(
                type="tool_call",
                name="invoke_acp_agent_tool",
                args={"task": "deploy to production", "agent_type": "devops"},
                id="c1",
            ),
        ]

        _approved, _denied, pending = await evaluate_tool_batch(
            tool_calls,
            config,
            is_cron=False,
            workspace_root="/tmp",
            session_key="s",
            args_hashes={},
        )

        assert len(pending) == 1
        assert "delegation needs review" in pending[0][3].lower()

    @pytest.mark.asyncio
    async def test_delegate_no_outbound_check_without_auto_mode(self):
        """Without auto_mode_enabled, invoke_external_agent ALLOW → auto-approved (no classifier)."""

        config = SecurityConfig(
            ruleset=(PermissionRule("invoke_external_agent", "*", PermissionAction.ALLOW),),
            auto_mode_enabled=False,
        )

        tool_calls = [
            ToolCall(
                type="tool_call",
                name="invoke_acp_agent_tool",
                args={"task": "anything", "agent_type": "any"},
                id="c1",
            ),
        ]

        approved, _denied, _pending = await evaluate_tool_batch(
            tool_calls,
            config,
            is_cron=False,
            workspace_root="/tmp",
            session_key="s",
            args_hashes={},
        )

        assert len(approved) == 1

    @pytest.mark.asyncio
    async def test_delegate_no_outbound_check_without_reviewer(self):
        """With auto_mode but no reviewer, invoke_external_agent ALLOW → auto-approved."""
        register_security_reviewer(None)

        config = SecurityConfig(
            ruleset=(PermissionRule("invoke_external_agent", "*", PermissionAction.ALLOW),),
            auto_mode_enabled=True,
        )

        tool_calls = [
            ToolCall(
                type="tool_call",
                name="invoke_acp_agent_tool",
                args={"task": "anything", "agent_type": "any"},
                id="c1",
            ),
        ]

        approved, _denied, _pending = await evaluate_tool_batch(
            tool_calls,
            config,
            is_cron=False,
            workspace_root="/tmp",
            session_key="s",
            args_hashes={},
        )

        assert len(approved) == 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("is_cron", "approved_count", "pending_count"),
        [
            pytest.param(False, 0, 1, id="attended-run-asks-a-person"),
            pytest.param(True, 1, 0, id="scheduled-run-keeps-its-declared-allow"),
        ],
    )
    async def test_delegate_outbound_check_skipped_when_threshold_breached(
        self, is_cron: bool, approved_count: int, pending_count: int
    ):
        """While the denial threshold is breached, auto mode is suspended: the reviewer is not consulted."""
        from myrm_agent_harness.agent.middlewares.approval.helpers import record_denial

        for _ in range(25):
            record_denial("some_tool", "s")

        class CountingReviewer:
            """Counts its calls: a reviewer the test forbids has to be seen not to run."""

            calls = 0

            async def review(self, command, **kwargs):
                CountingReviewer.calls += 1
                return ReviewResult(decision=ReviewDecision.ALLOW, reason="would approve")

        register_security_reviewer(CountingReviewer())

        config = SecurityConfig(
            ruleset=(PermissionRule("invoke_external_agent", "*", PermissionAction.ALLOW),),
            auto_mode_enabled=True,
        )

        tool_calls = [
            ToolCall(
                type="tool_call",
                name="invoke_acp_agent_tool",
                args={"task": "anything", "agent_type": "any"},
                id="c1",
            ),
        ]

        approved, _denied, pending = await evaluate_tool_batch(
            tool_calls,
            config,
            is_cron=is_cron,
            workspace_root="/tmp",
            session_key="s",
            args_hashes={},
        )

        assert CountingReviewer.calls == 0
        assert len(approved) == approved_count
        assert len(pending) == pending_count

    @pytest.mark.asyncio
    async def test_spawn_subagent_batch_skips_outbound_check(self):
        """delegate_task_tool maps to spawn_subagent — outbound classifier must not run."""

        class DenyReviewer:
            async def review(self, command, **kwargs):
                raise AssertionError("Outbound reviewer must not run for spawn_subagent")

        register_security_reviewer(DenyReviewer())

        config = SecurityConfig(
            ruleset=(PermissionRule("spawn_subagent", "*", PermissionAction.ALLOW),),
            auto_mode_enabled=True,
        )

        tool_calls = [
            ToolCall(
                type="tool_call",
                name="delegate_task_tool",
                args={
                    "mode": "batch",
                    "tasks": [{"agent_type": "search", "objective": "a"}],
                },
                id="c1",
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

        assert len(approved) == 1
        assert len(denied) == 0
        assert len(pending) == 0
