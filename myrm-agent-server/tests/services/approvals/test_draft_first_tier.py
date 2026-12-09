"""Tests for R13: draft-first tier — tool sends stage as outbound_draft when the channel is in the tier."""

from __future__ import annotations

import pytest
from myrm_agent_harness.core.security.tool_registry import (
    register_third_party_visible_tools,
    reset_third_party_visible_registry,
)

from app.services.approvals.draft_first_tier import (
    DraftFirstTierError,
    should_stage_outbound,
    stage_tool_send_as_draft,
)


@pytest.fixture(autouse=True)
def _clean():
    reset_third_party_visible_registry()
    yield
    reset_third_party_visible_registry()


class _StubRegistry:
    def __init__(self) -> None:
        self.created: list[dict] = []

    def create_approval(self, **kwargs: object) -> None:
        self.created.append(kwargs)


class TestShouldStageOutbound:
    def test_tpv_tool_in_tier_channel_stages(self) -> None:
        register_third_party_visible_tools(("mcp__slack__slack_post_message",))
        assert should_stage_outbound("mcp__slack__slack_post_message", "slack", frozenset({"slack"})) is True

    def test_tpv_tool_not_in_tier_channel_does_not_stage(self) -> None:
        register_third_party_visible_tools(("mcp__slack__slack_post_message",))
        assert should_stage_outbound("mcp__slack__slack_post_message", "web", frozenset({"slack"})) is False

    def test_non_tpv_tool_never_stages(self) -> None:
        register_third_party_visible_tools(("mcp__slack__slack_post_message",))
        assert should_stage_outbound("file_read_tool", "slack", frozenset({"slack"})) is False

    def test_unregistered_tool_never_stages(self) -> None:
        assert should_stage_outbound("mcp__slack__slack_post_message", "slack", frozenset({"slack"})) is False

    def test_empty_tier_set_never_stages(self) -> None:
        register_third_party_visible_tools(("mcp__slack__slack_post_message",))
        assert should_stage_outbound("mcp__slack__slack_post_message", "slack", frozenset()) is False


class TestStageToolSendAsDraft:
    def test_staging_creates_outbound_draft_approval(self) -> None:
        registry = _StubRegistry()
        approval_id = stage_tool_send_as_draft(
            registry,
            tool_name="mcp__slack__slack_post_message",
            target="#general",
            content="hello team",
            chat_id="chat-123",
            session_id="session-456",
        )
        assert len(registry.created) == 1
        record = registry.created[0]
        assert record["approval_type"] == "outbound_draft"
        assert record["chat_id"] == "chat-123"
        assert record["payload"]["tool_name"] == "mcp__slack__slack_post_message"
        assert record["payload"]["target"] == "#general"
        assert record["payload"]["content"] == "hello team"
        assert record["payload"]["origin"] == "tool_send"
        assert len(approval_id) == 36  # UUID


class TestDraftFirstTierError:
    def test_error_carries_draft_code(self) -> None:
        err = DraftFirstTierError(tool_name="x", draft_code="abc12345", target="#ch")
        assert err.tool_name == "x"
        assert err.draft_code == "abc12345"
        assert err.target == "#ch"