"""Tests for the draft-first tier — tool sends stage as outbound_draft when the channel is in the tier."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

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
from app.services.approvals.registry import ApprovalRegistry


@pytest.fixture(autouse=True)
def _clean():
    reset_third_party_visible_registry()
    yield
    reset_third_party_visible_registry()
    from app.core.security.third_party_visible_tools import (
        register_server_third_party_visible_tools,
    )

    register_server_third_party_visible_tools()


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
    @pytest.mark.asyncio
    async def test_staging_creates_outbound_draft_approval(self) -> None:
        """The call goes through the real ApprovalRegistry.create_approval contract."""
        record = SimpleNamespace(id="a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6")
        with patch.object(
            ApprovalRegistry,
            "create_approval",
            new=AsyncMock(return_value=record),
        ) as create_mock:
            approval_id = await stage_tool_send_as_draft(
                tool_name="mcp__slack__slack_post_message",
                target="#general",
                content="hello team",
                chat_id="chat-123",
                session_id="session-456",
                agent_id="agent-9",
            )
        assert approval_id == record.id
        create_mock.assert_awaited_once()
        kwargs = create_mock.await_args.kwargs
        assert kwargs["action_type"] == "outbound_draft"
        assert kwargs["agent_id"] == "agent-9"
        assert kwargs["severity"] == "info"
        assert kwargs["chat_id"] == "chat-123"
        assert kwargs["payload"]["tool_name"] == "mcp__slack__slack_post_message"
        assert kwargs["payload"]["target"] == "#general"
        assert kwargs["payload"]["content"] == "hello team"
        assert kwargs["payload"]["origin"] == "tool_send"

    @pytest.mark.asyncio
    async def test_staging_defaults_to_default_agent_when_unspecified(self) -> None:
        record = SimpleNamespace(id="b1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6")
        with patch.object(
            ApprovalRegistry,
            "create_approval",
            new=AsyncMock(return_value=record),
        ) as create_mock:
            await stage_tool_send_as_draft(
                tool_name="mcp__slack__slack_post_message",
                target="#general",
                content="hello",
                chat_id="chat-123",
                session_id="session-456",
            )
        assert create_mock.await_args.kwargs["agent_id"] == "default"


class TestDraftFirstTierError:
    def test_error_carries_draft_code(self) -> None:
        err = DraftFirstTierError(tool_name="x", draft_code="abc12345", target="#ch")
        assert err.tool_name == "x"
        assert err.draft_code == "abc12345"
        assert err.target == "#ch"
        assert "abc12345" in str(err)
        assert "x" in str(err)


class TestChannelNotifyDraftFirstWiring:
    @pytest.mark.asyncio
    async def test_channel_notify_stages_in_draft_first_interactive_mode(self) -> None:
        from app.services.agent.outbound_notify.channel_notify_tool import create_channel_notify_tool
        from app.services.agent.outbound_notify.types import NotifyResult, NotifyTarget, NotifyToolConfig

        register_third_party_visible_tools(("channel_notify_tool",))

        class _StubSender:
            def __init__(self) -> None:
                self.calls: list[tuple[NotifyTarget, str]] = []

            async def send(self, target: NotifyTarget, body: str, media=()) -> NotifyResult:
                self.calls.append((target, body))
                return NotifyResult(success=True, channel=target.channel, message_id="m1")

        sender = _StubSender()
        config = NotifyToolConfig(
            destinations={"slack:general": NotifyTarget(channel="slack", recipient_id="C123")}
        )
        tool = create_channel_notify_tool(sender, config, agent_id="agent-1", unattended_mode=False)
        staged_record = SimpleNamespace(id="d1e2f3a4b5c6d7e8")

        with (
            patch(
                "app.services.agent.outbound_notify.channel_notify_tool._load_draft_first_channels",
                new=AsyncMock(return_value=frozenset({"slack"})),
            ),
            patch.object(ApprovalRegistry, "create_approval", new=AsyncMock(return_value=staged_record)) as create_mock,
        ):
            output = await tool.ainvoke({"destination": "slack:general", "body": "hello world"})

        assert sender.calls == []
        assert "d1e2f3a4" in output
        create_mock.assert_awaited_once()
        payload = create_mock.await_args.kwargs["payload"]
        assert payload["origin"] == "tool_send"
        assert payload["channel"] == "slack"
        assert payload["recipient_id"] == "C123"
        assert "outbound" in payload

    @pytest.mark.asyncio
    async def test_unattended_mode_bypasses_draft_first_staging(self) -> None:
        from app.services.agent.outbound_notify.channel_notify_tool import create_channel_notify_tool
        from app.services.agent.outbound_notify.types import NotifyResult, NotifyTarget, NotifyToolConfig

        register_third_party_visible_tools(("channel_notify_tool",))

        class _StubSender:
            def __init__(self) -> None:
                self.calls: list[str] = []

            async def send(self, target: NotifyTarget, body: str, media=()) -> NotifyResult:
                self.calls.append(body)
                return NotifyResult(success=True, channel=target.channel, message_id="m1")

        sender = _StubSender()
        config = NotifyToolConfig(
            destinations={"slack:general": NotifyTarget(channel="slack", recipient_id="C123")}
        )
        tool = create_channel_notify_tool(sender, config, agent_id="agent-1", unattended_mode=True)

        with patch(
            "app.services.agent.outbound_notify.channel_notify_tool._load_draft_first_channels",
            new=AsyncMock(return_value=frozenset({"slack"})),
        ):
            output = await tool.ainvoke({"destination": "slack:general", "body": "cron alert"})

        assert sender.calls == ["cron alert"]
        assert "sent successfully" in output