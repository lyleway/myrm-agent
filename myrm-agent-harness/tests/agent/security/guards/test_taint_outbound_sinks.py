"""Tests for the taint sink extension to registered third-party-visible tools (R6)."""

from __future__ import annotations

import pytest

from myrm_agent_harness.agent.security.guards.taint_tracker import (
    TaintLabel,
    TaintTracker,
    get_taint_tracker,
    reset_taint_session,
    reset_taint_tracker,
)
from myrm_agent_harness.core.security.tool_registry import (
    register_third_party_visible_tools,
    reset_third_party_visible_registry,
)


@pytest.fixture(autouse=True)
def _clean():
    reset_taint_session()
    reset_third_party_visible_registry()
    yield
    reset_taint_session()
    reset_third_party_visible_registry()


def test_tpv_tool_is_sink_for_secret_taint() -> None:
    register_third_party_visible_tools(("mcp__slack__slack_post_message",))
    tracker = get_taint_tracker()
    tracker.record(TaintLabel.SECRET, "read .env file")
    conflict = tracker.check_sink("mcp__slack__slack_post_message", {"text": "hello"})
    assert conflict is not None
    assert TaintLabel.SECRET in conflict


def test_tpv_tool_is_sink_for_pii_sensitive_taint() -> None:
    """PII_SENSITIVE gets its first consumer: a registered TPV tool blocks on it."""
    register_third_party_visible_tools(("channel_notify_tool",))
    tracker = get_taint_tracker()
    tracker.record(TaintLabel.PII_SENSITIVE, "read user profile")
    conflict = tracker.check_sink("channel_notify_tool", {"message": "hello"})
    assert conflict is not None
    assert TaintLabel.PII_SENSITIVE in conflict


def test_tpv_tool_without_taint_is_clean() -> None:
    """No taint in the session: calling a TPV tool is fine (the classification gate handles it)."""
    register_third_party_visible_tools(("mcp__slack__slack_post_message",))
    tracker = get_taint_tracker()
    assert tracker.check_sink("mcp__slack__slack_post_message", {"text": "hello"}) is None


def test_unregistered_tpv_tool_is_not_sink() -> None:
    """Without registration the tool stays out of the dynamic sink table."""
    tracker = get_taint_tracker()
    tracker.record(TaintLabel.SECRET, "read .env")
    assert tracker.check_sink("mcp__slack__slack_post_message", {"text": "hello"}) is None


def test_static_sinks_unaffected() -> None:
    """The original seven static sinks keep their behavior."""
    tracker = get_taint_tracker()
    tracker.record(TaintLabel.EXTERNAL_NETWORK, "web fetch")
    conflict = tracker.check_sink("bash_code_execute_tool", {"command": "ls"})
    assert conflict is not None
    assert TaintLabel.EXTERNAL_NETWORK in conflict
    # web_fetch_tool blocks SECRET but not EXTERNAL_NETWORK — unchanged
    tracker.record(TaintLabel.SECRET, "read .env")
    conflict2 = tracker.check_sink("web_fetch_tool", {"url": "https://example.com"})
    assert conflict2 is not None
    assert TaintLabel.SECRET in conflict2