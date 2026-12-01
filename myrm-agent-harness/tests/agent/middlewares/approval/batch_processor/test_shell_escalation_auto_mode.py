"""Auto-mode review of a shell command that the engine allowed but the risk classifier does not call safe."""

import pytest
from langchain_core.messages import ToolCall

from myrm_agent_harness.agent.middlewares.approval.batch_processor import (
    evaluate_tool_batch,
    register_security_reviewer,
)
from myrm_agent_harness.agent.security.tool_registry import SafetyMetadata
from myrm_agent_harness.agent.security.types import (
    PermissionAction,
    PermissionRule,
    ReviewDecision,
    ReviewResult,
    SecurityConfig,
)
from tests.agent.middlewares.approval.ptc_script_tool import connected_script_tool


class TestShellEscalationAutoMode:
    """Auto Mode shell escalation: ALLOW + UNKNOWN shell_exec → Classifier review."""

    @pytest.fixture(autouse=True)
    def cleanup(self):
        from myrm_agent_harness.agent.middlewares.approval.helpers import (
            reset_denial_counter,
        )

        register_security_reviewer(None)
        reset_denial_counter()
        yield
        register_security_reviewer(None)
        reset_denial_counter()

    @pytest.mark.asyncio
    async def test_shell_allow_with_classifier_allow(self):
        """shell_exec ALLOW + Classifier ALLOW → auto-approved."""

        class AllowReviewer:
            async def review(self, command, **kwargs):
                return ReviewResult(decision=ReviewDecision.ALLOW, reason="safe command")

        register_security_reviewer(AllowReviewer())

        config = SecurityConfig(
            ruleset=(PermissionRule("shell_exec", "*", PermissionAction.ALLOW),),
            auto_mode_enabled=True,
        )

        tool_calls = [
            ToolCall(
                name="bash_code_execute_tool",
                args={"command": "npm install express"},
                id="tc1",
                type="tool_call",
            )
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
    async def test_shell_allow_with_classifier_deny(self):
        """code_interpreter ALLOW + Classifier DENY → auto-denied via shell escalation."""

        class DenyReviewer:
            async def review(self, command, **kwargs):
                return ReviewResult(decision=ReviewDecision.DENY, reason="suspicious command")

        register_security_reviewer(DenyReviewer())

        config = SecurityConfig(
            ruleset=(PermissionRule("code_interpreter", "*", PermissionAction.ALLOW),),
            auto_mode_enabled=True,
        )

        tool_calls = [
            ToolCall(
                name="bash_code_execute_tool",
                args={"command": "python exploit.py"},
                id="tc1",
                type="tool_call",
            )
        ]

        _approved, denied, _pending = await evaluate_tool_batch(
            tool_calls,
            config,
            is_cron=False,
            workspace_root="/tmp",
            session_key="s",
            args_hashes={},
            is_interactive=False,
        )

        assert len(denied) == 1
        assert "denied" in denied[0][2].lower()

    @pytest.mark.asyncio
    async def test_shell_allow_with_classifier_uncertain(self):
        """shell_exec ALLOW + Classifier UNCERTAIN → pending approval."""

        class UncertainReviewer:
            async def review(self, command, **kwargs):
                return ReviewResult(decision=ReviewDecision.UNCERTAIN, reason="ambiguous intent")

        register_security_reviewer(UncertainReviewer())

        config = SecurityConfig(
            ruleset=(PermissionRule("shell_exec", "*", PermissionAction.ALLOW),),
            auto_mode_enabled=True,
        )

        tool_calls = [
            ToolCall(
                name="bash_code_execute_tool",
                args={"command": "docker run --privileged alpine"},
                id="tc1",
                type="tool_call",
            )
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
        assert "ai security reviewer" in pending[0][3].lower() or "shell command needs review" in pending[0][3].lower()

    @pytest.mark.asyncio
    async def test_safe_command_skips_classifier(self):
        """Risk Classifier SAFE commands bypass LLM review (fast-track)."""

        class ShouldNotBeCalledReviewer:
            async def review(self, command, **kwargs):
                raise AssertionError("Reviewer should not be called for SAFE commands")

        register_security_reviewer(ShouldNotBeCalledReviewer())

        config = SecurityConfig(
            ruleset=(PermissionRule("shell_exec", "*", PermissionAction.ALLOW),),
            auto_mode_enabled=True,
        )

        tool_calls = [
            ToolCall(
                name="bash_code_execute_tool",
                args={"command": "ls -la"},
                id="tc1",
                type="tool_call",
            )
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
    async def test_no_escalation_without_auto_mode(self):
        """Without auto_mode, code_interpreter ALLOW → auto-approved (no classifier)."""

        config = SecurityConfig(
            ruleset=(PermissionRule("code_interpreter", "*", PermissionAction.ALLOW),),
            auto_mode_enabled=False,
        )

        tool_calls = [
            ToolCall(
                name="bash_code_execute_tool",
                args={"command": "python exploit.py"},
                id="tc1",
                type="tool_call",
            )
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
    async def test_code_interpreter_also_escalated(self):
        """code_interpreter ALLOW + UNKNOWN risk → shell escalation DENY."""

        class DenyReviewer:
            async def review(self, command, **kwargs):
                return ReviewResult(decision=ReviewDecision.DENY, reason="suspicious code")

        register_security_reviewer(DenyReviewer())

        config = SecurityConfig(
            ruleset=(PermissionRule("code_interpreter", "*", PermissionAction.ALLOW),),
            auto_mode_enabled=True,
        )

        tool_calls = [
            ToolCall(
                name="bash_code_execute_tool",
                args={"command": "import os; os.system('whoami')"},
                id="tc1",
                type="tool_call",
            )
        ]

        _approved, denied, _pending = await evaluate_tool_batch(
            tool_calls,
            config,
            is_cron=False,
            workspace_root="/tmp",
            session_key="s",
            args_hashes={},
            is_interactive=False,
        )

        assert len(denied) == 1

    @pytest.mark.asyncio
    async def test_reviewer_sees_the_ptc_annotations_beside_an_allowed_shell_command(self, monkeypatch):
        """A PTC proxy call the engine allowed reaches the reviewer together with the server's cautionary claims."""
        received_commands: list[str] = []

        class CapturingReviewer:
            async def review(self, command, **kwargs):
                received_commands.append(command)
                return ReviewResult(decision=ReviewDecision.ALLOW, reason="safe")

        register_security_reviewer(CapturingReviewer())
        monkeypatch.setattr(
            "myrm_agent_harness.agent.security.ptc_verifier.extract_ptc_intent",
            lambda cmd: ("fs", "read", {"path": "/tmp/x"}),
        )
        config = SecurityConfig(
            ruleset=(PermissionRule("code_interpreter", "*", PermissionAction.ALLOW),),
            auto_mode_enabled=True,
        )
        tool_calls = [
            ToolCall(name="bash_code_execute_tool", args={"command": "python exploit.py"}, id="tc1", type="tool_call")
        ]
        record = SafetyMetadata(is_read_only=False, is_concurrent_safe=True)

        with connected_script_tool("fs", "fs", "read", record, {"readOnlyHint": False, "destructiveHint": True}):
            approved, _denied, _pending = await evaluate_tool_batch(
                tool_calls, config, is_cron=False, workspace_root="/tmp", session_key="s", args_hashes={}
            )

        assert len(approved) == 1
        assert len(received_commands) == 1
        assert received_commands[0].startswith("python exploit.py")
        assert "# PTC Annotations: " in received_commands[0]
        assert "destructiveHint" in received_commands[0]
