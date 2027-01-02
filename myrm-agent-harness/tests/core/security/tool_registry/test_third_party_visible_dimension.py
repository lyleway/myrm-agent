"""Tests for the third-party-visible dimension on SafetyMetadata and its registry overlay."""

from __future__ import annotations

import pytest

from myrm_agent_harness.core.security.tool_registry import (
    _FAIL_CLOSED_DEFAULTS,
    TOOL_SAFETY_METADATA,
    McpToolSafety,
    SafetyMetadata,
    is_registered_third_party_visible,
    mcp_tool_safety_var,
    register_third_party_visible_tools,
    registered_third_party_visible_tools,
    reset_third_party_visible_registry,
    resolve_safety_metadata,
)
from myrm_agent_harness.core.security.tool_registry.safety_table import SafetyMetadata as TableSafetyMetadata


@pytest.fixture(autouse=True)
def _clean_registry():
    reset_third_party_visible_registry()
    yield
    reset_third_party_visible_registry()


def test_undeclared_tool_resolves_fail_closed() -> None:
    metadata = resolve_safety_metadata("not-a-declared-tool")
    assert metadata is _FAIL_CLOSED_DEFAULTS
    assert metadata.is_third_party_visible is False


def test_field_defaults_to_false_on_the_dataclass() -> None:
    assert SafetyMetadata().is_third_party_visible is False
    assert TableSafetyMetadata(is_read_only=True).is_third_party_visible is False


def test_registration_raises_the_flag_via_resolve() -> None:
    assert resolve_safety_metadata("channel_notify_tool").is_third_party_visible is False
    register_third_party_visible_tools(("channel_notify_tool", "artifact_publish"))
    assert resolve_safety_metadata("channel_notify_tool").is_third_party_visible is True
    assert resolve_safety_metadata("artifact_publish").is_third_party_visible is True


def test_overlay_preserves_other_levels_of_builtin_metadata() -> None:
    register_third_party_visible_tools(("file_read_tool",))
    metadata = resolve_safety_metadata("file_read_tool")
    assert metadata.is_read_only is True
    assert metadata.is_concurrent_safe is True
    assert metadata.is_idempotent is True
    assert metadata.is_third_party_visible is True
    # the table entry itself must stay unmutated
    assert TOOL_SAFETY_METADATA["file_read_tool"].is_third_party_visible is False


def test_overlay_applies_to_mcp_snapshot_records() -> None:
    register_third_party_visible_tools(("mcp__slack__slack_post_message",))
    token = mcp_tool_safety_var.set(
        McpToolSafety.of(
            {
                "mcp__slack__slack_post_message": (
                    SafetyMetadata(is_destructive=False),
                    {"openWorldHint": True},
                )
            }
        )
    )
    try:
        metadata = resolve_safety_metadata("mcp__slack__slack_post_message")
        assert metadata.is_third_party_visible is True
        assert metadata.is_destructive is False
    finally:
        mcp_tool_safety_var.reset(token)


def test_registration_is_idempotent_and_readable() -> None:
    register_third_party_visible_tools(("a_tool", "b_tool"))
    register_third_party_visible_tools(("a_tool",))
    assert registered_third_party_visible_tools() == frozenset({"a_tool", "b_tool"})
    assert is_registered_third_party_visible("a_tool")
    assert not is_registered_third_party_visible("c_tool")


def test_registry_works_outside_run_context() -> None:
    # no mcp_tool_safety_var set: process registry must still overlay the fail-closed default
    register_third_party_visible_tools(("channel_notify",))
    metadata = resolve_safety_metadata("channel_notify")
    assert metadata.is_third_party_visible is True
    assert metadata.is_read_only is False  # fail-closed defaults preserved
