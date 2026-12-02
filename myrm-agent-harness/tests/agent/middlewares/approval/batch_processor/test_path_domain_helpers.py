"""PTC path policy, domain HITL, runtime-domain helpers and tool-argument truncation."""

import pytest
from langchain_core.messages import ToolCall

from myrm_agent_harness.agent.middlewares.approval.batch_processor import (
    _truncate_tool_args,
    evaluate_tool_batch,
)
from myrm_agent_harness.agent.security.types import PermissionAction, PermissionRule, SecurityConfig
from tests.support.ptc_script_tool import connected_script_tool, script_calling


class TestPTCPathPolicy:
    @pytest.mark.asyncio
    async def test_ptc_path_in_forbidden_zone_is_denied(self):
        """A script whose first call names a forbidden path is denied before any card is shown."""
        config = SecurityConfig(ruleset=(PermissionRule("code_interpreter", "*", PermissionAction.ASK),))

        tool_calls = [
            ToolCall(
                type="tool_call",
                name="bash_code_execute_tool",
                args={"command": script_calling("mcp_filesystem_skill", "read_file", path="/etc/passwd")},
                id="c1",
            ),
        ]

        _approved, denied, pending = await evaluate_tool_batch(
            tool_calls,
            config,
            is_cron=False,
            workspace_root="/safe/workspace",
            session_key="s",
            args_hashes={},
        )

        assert pending == []
        assert len(denied) == 1
        assert "PTC Path policy violation: Path in forbidden zone: /etc/passwd" in denied[0][2]

    @pytest.mark.asyncio
    async def test_ptc_path_within_workspace_still_asks(self):
        """A PTC call whose path passes the path policy still asks: a read-only-looking record is no permission."""
        from myrm_agent_harness.agent.security.tool_registry import SafetyMetadata

        config = SecurityConfig(ruleset=(PermissionRule("code_interpreter", "*", PermissionAction.ASK),))

        tool_calls = [
            ToolCall(
                type="tool_call",
                name="bash_code_execute_tool",
                args={"command": script_calling("mcp_filesystem_skill", "read_file", path="/tmp/safe/file.txt")},
                id="c1",
            ),
        ]

        record = SafetyMetadata(is_read_only=True, is_concurrent_safe=True)
        with connected_script_tool("mcp_filesystem_skill", "filesystem", "read_file", record, {}):
            approved, _denied, pending = await evaluate_tool_batch(
                tool_calls,
                config,
                is_cron=False,
                workspace_root="/tmp/safe",
                session_key="s",
                args_hashes={},
            )

        assert len(approved) == 0
        assert len(pending) == 1

    @pytest.mark.asyncio
    async def test_ptc_path_ask_escalation(self):
        """A path outside the zones (not forbidden) asks, with the engine's code kept for the card."""
        from myrm_agent_harness.agent.security.approval_reason import ApprovalReasonCode, CodedReason
        from myrm_agent_harness.agent.security.tool_registry import SafetyMetadata

        config = SecurityConfig(
            ruleset=(PermissionRule("code_interpreter", "*", PermissionAction.ASK),),
        )

        tool_calls = [
            ToolCall(
                type="tool_call",
                name="bash_code_execute_tool",
                args={"command": script_calling("mcp_filesystem_skill", "write_file", path="/other/dir/config.yaml")},
                id="c1",
            ),
        ]

        record = SafetyMetadata(is_read_only=False, is_concurrent_safe=True)
        with connected_script_tool(
            "mcp_filesystem_skill", "filesystem", "write_file", record, {"destructiveHint": True}
        ):
            _approved, _denied, pending = await evaluate_tool_batch(
                tool_calls,
                config,
                is_cron=False,
                workspace_root="/tmp/workspace",
                session_key="s",
                args_hashes={},
            )

        assert len(pending) == 1
        reason = pending[0][3]
        assert reason.startswith("PTC Path outside allowed zones")
        assert isinstance(reason, CodedReason)
        assert reason.code is ApprovalReasonCode.PATH_OUTSIDE_ZONES


class TestInternalHelpers:
    def test_get_runtime_domains_creates_the_set_on_first_access(self):
        """A context that never reset the runtime domains gets an empty set, and keeps using that one."""
        from contextvars import Context

        from myrm_agent_harness.agent.middlewares.approval.batch_processor import (
            _get_runtime_domains,
        )

        def _access_twice() -> tuple[set[str], set[str]]:
            return _get_runtime_domains(), _get_runtime_domains()

        # An empty Context, unlike a copy of the current one, has not been through the isolation fixture's reset.
        first, second = Context().run(_access_twice)

        assert first == set()
        assert first is second


class TestDomainHITL:
    @pytest.mark.asyncio
    async def test_domain_runtime_allow(self):
        """Tool with URL matching runtime-approved domain should be auto-approved."""
        from myrm_agent_harness.agent.middlewares.approval.batch_processor import (
            _get_runtime_domains,
        )

        domains = _get_runtime_domains()
        domains.add("api.example.com")

        config = SecurityConfig(
            ruleset=(PermissionRule("browser_navigate_tool", "*", PermissionAction.ASK),),
            domain_hitl_enabled=True,
        )

        tool_calls = [
            ToolCall(
                type="tool_call",
                name="browser_navigate_tool",
                args={"url": "https://api.example.com/page"},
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

        assert len(approved) == 1, "Runtime-approved domain should auto-approve"

    @pytest.mark.asyncio
    async def test_domain_not_yet_approved_still_asks(self):
        """A navigation to a domain the session has not approved is asked about, however many others it has."""
        from myrm_agent_harness.agent.middlewares.approval.batch_processor import (
            _get_runtime_domains,
        )

        _get_runtime_domains().add("api.example.com")
        config = SecurityConfig(
            ruleset=(PermissionRule("browser_navigate_tool", "*", PermissionAction.ASK),),
            domain_hitl_enabled=True,
        )
        tool_calls = [
            ToolCall(
                type="tool_call",
                name="browser_navigate_tool",
                args={"url": "https://other.example.org/page"},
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

        assert approved == []
        assert len(pending) == 1


class TestTruncateToolArgs:
    def test_short_values_unchanged(self):
        args = {"command": "ls -la", "path": "/tmp/file.txt"}
        result = _truncate_tool_args(args)
        assert result == args

    def test_long_string_truncated(self):
        long_val = "x" * 2000
        args = {"content": long_val, "path": "/tmp"}
        result = _truncate_tool_args(args)
        assert result["path"] == "/tmp"
        assert len(str(result["content"])) < 2000
        assert "truncated" in str(result["content"])
        assert "1000 chars" in str(result["content"])

    def test_custom_max_chars(self):
        args = {"data": "a" * 200}
        result = _truncate_tool_args(args, max_chars=50)
        assert len(str(result["data"])) < 200
        assert "truncated 150 chars" in str(result["data"])

    def test_non_string_values_unchanged(self):
        args = {"count": 42, "flag": True, "items": [1, 2, 3]}
        result = _truncate_tool_args(args)
        assert result == args

    def test_empty_dict(self):
        assert _truncate_tool_args({}) == {}

    def test_exact_boundary(self):
        args = {"data": "x" * 1000}
        result = _truncate_tool_args(args)
        assert result["data"] == "x" * 1000
