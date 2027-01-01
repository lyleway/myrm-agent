"""Approval middleware edge cases: the denial counter and allowlist matching levels."""

import time

import pytest
from langchain_core.messages import ToolCall

from myrm_agent_harness.agent.middlewares.approval import (
    add_to_allowlist_if_needed,
    record_denial,
    reset_denial_counter,
    set_approval_user_id,
)
from myrm_agent_harness.agent.security.approval_flow import AllowlistEntry
from myrm_agent_harness.agent.security.types import (
    PermissionAction,
    PermissionRule,
    SecurityConfig,
)

from ._approval_edge_support import _isolation  # noqa: F401  (autouse fixture)


@pytest.mark.asyncio
async def test_denial_counter_threshold_reached():
    """Test that denial counter triggers guidance and escalation at threshold."""
    reset_denial_counter()

    hint1 = record_denial("tool_a")
    assert "Find a safer alternative" in hint1, "First denial should provide guidance"
    assert "Auto-mode is being suspended" not in hint1

    hint2 = record_denial("tool_b")
    assert "Find a safer alternative" in hint2, "Second denial should provide guidance"
    assert "Auto-mode is being suspended" not in hint2

    hint3 = record_denial("tool_c")
    assert "3 consecutive denials" in hint3, "Third denial should trigger threshold"
    assert "Auto-mode is being suspended" in hint3


@pytest.mark.asyncio
async def test_denial_counter_lookup_error():
    """Test denial counter handles fresh ContextVar gracefully."""
    from myrm_agent_harness.agent.middlewares.approval.helpers import _denial_state_var

    _denial_state_var.set(type(_denial_state_var.get())())

    hint = record_denial("test_tool")
    assert "Find a safer alternative" in hint


@pytest.mark.asyncio
async def test_add_to_allowlist_permission_level():
    """Test permission-level allowlist (allow_always=True)."""
    from myrm_agent_harness.agent.security.approval_flow import get_allowlist

    allowlist = get_allowlist()

    await add_to_allowlist_if_needed(
        allow_always=True,
        user_id="user123",
        permission_type="network",
        tool_name="web_search",
        tool_args_hash="abc123",
    )

    assert allowlist.check("user123", "network", "web_search", "abc123")
    assert allowlist.check("user123", "network", "other_tool", "xyz")


@pytest.mark.asyncio
async def test_add_to_allowlist_tool_level():
    """Test tool-level allowlist (allow_always={'tool': True})."""
    from myrm_agent_harness.agent.security.approval_flow import get_allowlist

    allowlist = get_allowlist()

    await add_to_allowlist_if_needed(
        allow_always={"tool": True},
        user_id="user123",
        permission_type="code_interpreter",
        tool_name="bash_code_execute_tool",
        tool_args_hash="abc123",
    )

    assert allowlist.check("user123", "code_interpreter", "bash_code_execute_tool", "xyz")
    assert not allowlist.check("user123", "code_interpreter", "other_tool", "xyz")


@pytest.mark.asyncio
async def test_add_to_allowlist_exact_match():
    """Test exact match allowlist (allow_always={'tool': True, 'args': True})."""
    from myrm_agent_harness.agent.security.approval_flow import get_allowlist

    allowlist = get_allowlist()

    await add_to_allowlist_if_needed(
        allow_always={"tool": True, "args": True},
        user_id="user123",
        permission_type="code_interpreter",
        tool_name="bash_code_execute_tool",
        tool_args_hash="abc123",
    )

    assert allowlist.check("user123", "code_interpreter", "bash_code_execute_tool", "abc123")
    assert not allowlist.check("user123", "code_interpreter", "bash_code_execute_tool", "xyz")


@pytest.mark.asyncio
async def test_add_to_allowlist_pattern_match():
    """Pattern allow-always stores glob and matches variant shell commands."""
    from myrm_agent_harness.agent.security.approval_flow import get_allowlist

    allowlist = get_allowlist()

    await add_to_allowlist_if_needed(
        allow_always={"tool": True, "pattern": True},
        user_id="user123",
        permission_type="code_interpreter",
        tool_name="bash_code_execute_tool",
        tool_args_hash="ignored_hash",
        tool_command="curl -sS http://127.0.0.1:9/ALLOWLIST_LIVE_PROBE",
    )

    assert allowlist.check(
        "user123",
        "code_interpreter",
        "bash_code_execute_tool",
        "different_hash",
        command="curl -sS http://127.0.0.1:9/other-path",
    )
    assert not allowlist.check(
        "user123",
        "code_interpreter",
        "bash_code_execute_tool",
        "different_hash",
        command="npm install lodash",
    )


@pytest.mark.asyncio
async def test_add_to_allowlist_pattern_skips_compound_shell():
    """Compound shell must not create a pattern allowlist entry."""
    from myrm_agent_harness.agent.security.approval_flow import get_allowlist

    allowlist = get_allowlist()

    await add_to_allowlist_if_needed(
        allow_always={"tool": True, "pattern": True},
        user_id="user123",
        permission_type="code_interpreter",
        tool_name="bash_code_execute_tool",
        tool_command="curl -sS http://127.0.0.1:9/probe && rm -rf /",
    )

    assert not allowlist.check(
        "user123",
        "code_interpreter",
        "bash_code_execute_tool",
        None,
        command="curl -sS http://127.0.0.1:9/probe",
    )


@pytest.mark.asyncio
async def test_pattern_allowlist_auto_approves_bash_in_evaluate_tool_batch():
    """evaluate_tool_batch auto-approves when pattern allowlist matches shell command."""
    from myrm_agent_harness.agent.middlewares.approval.batch_processor import (
        evaluate_tool_batch,
    )
    from myrm_agent_harness.agent.security.approval_flow import get_allowlist

    config = SecurityConfig(ruleset=(PermissionRule("code_interpreter", "*", PermissionAction.ASK),))
    set_approval_user_id("user123")

    allowlist = get_allowlist()
    await allowlist.add(
        "user123",
        AllowlistEntry(
            permission="code_interpreter",
            tool_name="bash_code_execute_tool",
            command_pattern="curl -sS *",
        ),
    )

    tool_call = ToolCall(
        type="tool_call",
        name="bash_code_execute_tool",
        args={"command": "curl -sS http://127.0.0.1:9/other"},
        id="call_curl_pattern",
    )

    auto_approved, auto_denied, pending = await evaluate_tool_batch(
        tool_calls=[tool_call],
        config=config,
        is_cron=False,
        workspace_root="/tmp",
        session_key="sess_pattern_allowlist",
        args_hashes={0: "hash_a"},
    )

    assert len(auto_approved) == 1
    assert len(auto_denied) == 0
    assert len(pending) == 0
    assert auto_approved[0][1].get("id") == "call_curl_pattern"


@pytest.mark.asyncio
async def test_add_to_allowlist_no_user_id():
    """Test that allowlist is not added when user_id is empty."""
    from myrm_agent_harness.agent.security.approval_flow import get_allowlist

    allowlist = get_allowlist()

    await add_to_allowlist_if_needed(allow_always=True, user_id="", permission_type="network", tool_name="web_search")

    assert not allowlist.check("", "network", "web_search", None)


@pytest.mark.asyncio
async def test_add_to_allowlist_invalid_type():
    """Test that invalid allow_always type is handled gracefully."""
    from myrm_agent_harness.agent.security.approval_flow import get_allowlist

    allowlist = get_allowlist()

    await add_to_allowlist_if_needed(
        allow_always="invalid",
        user_id="user123",
        permission_type="network",
        tool_name="web_search",
    )

    assert not allowlist.check("user123", "network", "web_search", None)


@pytest.mark.asyncio
async def test_add_to_allowlist_with_ttl_seconds():
    """Test that ttl_seconds creates time-bound allowlist entry."""

    from myrm_agent_harness.agent.security.approval_flow import get_allowlist

    allowlist = get_allowlist()
    now = time.time()

    await add_to_allowlist_if_needed(
        allow_always={"tool": True, "ttl_seconds": 3600},
        user_id="user_ttl",
        permission_type="network",
        tool_name="web_search",
    )

    entries = allowlist._entries.get("user_ttl", {})
    assert len(entries) >= 1
    found_entry = None
    for _k, e in entries.items():
        if e.permission == "network" and e.tool_name == "web_search":
            found_entry = e
            break
    assert found_entry is not None
    assert found_entry.expires_at is not None
    assert abs(found_entry.expires_at - (now + 3600)) < 5.0
    assert allowlist.check("user_ttl", "network", "web_search", None) is True
