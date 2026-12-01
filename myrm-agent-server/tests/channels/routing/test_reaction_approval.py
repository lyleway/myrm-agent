"""End-to-end coverage of the cross-channel reaction approval pipeline.

Verifies the three pillars of the reaction approval contract:

1.  ``parse_approval_command`` recognises the unified three-tier emoji /
    text alphabet (``allow_once`` / ``allow_always`` / ``deny``) including
    skin-tone modifiers and variation selectors.
2.  ``RouterCommandsMixin._is_reaction_approval_valid`` accepts a reaction
    only while the chat waits on an approval and only when it targets that
    approval's message.
3.  ``RouterCommandsMixin._handle_approval_command`` translates each tier
    into the harness ``apply_approval_decisions`` payload contract and
    routes the resume message back through the session gate.

These tests exercise the mixin directly with light-weight stubs so the
suite remains fast and deterministic without spinning up a real router.
Who may answer is covered through the real router in
``test_approval_authority.py``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.channels.routing.commands import (
    ApprovalDecision,
    DenyWithReason,
    RouterCommandsMixin,
    normalize_approval_emoji,
    parse_approval_command,
)
from app.channels.routing.pending_approvals import PendingApprovals
from app.channels.routing.router_keys import routing_session_key
from app.channels.routing.router_models import _ActiveTask
from app.channels.types import InboundMessage
from tests.support.pending_approvals import asked_in, empty_registry
from tests.support.risk_gate import API_KEY_RULE, SECRET, build_service_with_rules

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _MixinHost(RouterCommandsMixin):
    """Minimal stub satisfying ``RouterCommandsHost`` for the mixin under test."""

    _active_tasks: dict[str, _ActiveTask] = field(default_factory=dict)
    _pending_approvals: PendingApprovals = field(default_factory=empty_registry)
    _bus: MagicMock = field(default_factory=MagicMock)
    _gate: MagicMock = field(default_factory=MagicMock)


def _host() -> _MixinHost:
    bus = MagicMock()
    bus.publish_outbound = AsyncMock()
    bus.edit_channel_message = AsyncMock()
    gate = MagicMock()
    gate.submit = MagicMock()
    return _MixinHost(_bus=bus, _gate=gate)


def _reaction(
    *,
    emoji: str = "\U0001f44d",
    sender_id: str = "alice",
    channel: str = "slack",
    chat_id: str = "C1",
    target_message_id: str = "M1",
    is_group: bool = True,
) -> InboundMessage:
    return InboundMessage(
        channel=channel,
        sender_id=sender_id,
        content=emoji,
        chat_id=chat_id,
        is_group=is_group,
        message_id=target_message_id,
        metadata={
            "reaction": True,
            "target_message_id": target_message_id,
        },
    )


# ---------------------------------------------------------------------------
# 1. Three-tier emoji vocabulary
# ---------------------------------------------------------------------------


class TestThreeTierVocabulary:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("\U0001f44d", "allow_once"),
            ("\u2705", "allow_once"),
            ("\u2764", "allow_once"),
            ("\u267e\ufe0f", "allow_always"),  # ♾️ with variation selector
            ("\u2b50", "allow_always"),
            ("\U0001f44e", "deny"),
            ("\u274c", "deny"),
            ("\U0001f6ab", "deny"),
        ],
    )
    def test_recognised_emojis(self, raw: str, expected: ApprovalDecision) -> None:
        assert parse_approval_command(raw) == expected

    def test_skin_tone_modifier_is_stripped(self) -> None:
        assert parse_approval_command("\U0001f44d\U0001f3fe") == "allow_once"

    def test_variation_selector_is_stripped(self) -> None:
        assert parse_approval_command("\u267e\ufe0f") == "allow_always"

    def test_unknown_emoji_returns_none(self) -> None:
        assert parse_approval_command("\U0001f389") is None  # 🎉

    def test_normalize_helper_is_idempotent(self) -> None:
        emoji = "\U0001f44d\U0001f3fe\ufe0f"
        once = normalize_approval_emoji(emoji)
        twice = normalize_approval_emoji(once)
        assert once == twice == "\U0001f44d"


# ---------------------------------------------------------------------------
# 2. `_is_reaction_approval_valid`: the reaction answers the chat's open request
# ---------------------------------------------------------------------------


class TestReactionValidity:
    def _setup(self) -> _MixinHost:
        host = _host()
        host._pending_approvals.register(routing_session_key("slack", "C1"), asked_in("slack", "C1", card_message_id="M1"), None)
        return host

    def test_reaction_to_the_approval_message_is_valid(self) -> None:
        assert self._setup()._is_reaction_approval_valid(_reaction()) is True

    def test_reaction_that_names_no_target_message_is_valid(self) -> None:
        msg = _reaction()
        del msg.metadata["target_message_id"]
        assert self._setup()._is_reaction_approval_valid(msg) is True

    def test_target_message_mismatch_is_denied(self) -> None:
        msg = _reaction(target_message_id="OTHER")
        assert self._setup()._is_reaction_approval_valid(msg) is False

    def test_chat_that_waits_on_no_approval_is_denied(self) -> None:
        assert _host()._is_reaction_approval_valid(_reaction()) is False


# ---------------------------------------------------------------------------
# 3. `_handle_approval_command` resume payload contract
# ---------------------------------------------------------------------------


class TestHandleApprovalContract:
    def _setup(self, *, group: bool = True) -> tuple[_MixinHost, InboundMessage]:
        host = _host()
        key = routing_session_key("slack", "C1")
        asked = asked_in("slack", "C1", sender_id="alice", is_group=group, card_message_id="MSGID")
        host._pending_approvals.register(key, asked, None)
        msg = _reaction(sender_id="alice", is_group=group)
        return host, msg

    @pytest.mark.asyncio
    async def test_allow_once_payload(self) -> None:
        host, msg = self._setup()
        await host._handle_approval_command(msg, "allow_once")
        host._gate.submit.assert_called_once()
        resume = host._gate.submit.call_args[0][0].resume_value
        assert resume == {"decisions": [{"type": "approve"}]}

    @pytest.mark.asyncio
    async def test_allow_always_payload_has_camelcase_extension(self) -> None:
        host, msg = self._setup(group=False)
        await host._handle_approval_command(msg, "allow_always")
        resume = host._gate.submit.call_args[0][0].resume_value
        assert resume == {
            "decisions": [
                {"type": "approve", "extensions": {"allowAlways": True}},
            ]
        }

    @pytest.mark.asyncio
    async def test_deny_payload_includes_feedback(self) -> None:
        host, msg = self._setup()
        await host._handle_approval_command(msg, "deny")
        resume = host._gate.submit.call_args[0][0].resume_value
        decisions = resume["decisions"]
        assert decisions[0]["type"] == "reject"
        assert "Denied via slack" in decisions[0]["feedback"]

    @pytest.mark.asyncio
    async def test_batch_mixed_decisions(self) -> None:
        host, msg = self._setup(group=False)
        await host._handle_approval_command(msg, ["allow_once", "allow_always", "deny"])
        resume = host._gate.submit.call_args[0][0].resume_value
        types = [d["type"] for d in resume["decisions"]]
        assert types == ["approve", "approve", "reject"]
        assert resume["decisions"][1]["extensions"] == {"allowAlways": True}

    @pytest.mark.asyncio
    async def test_a_typed_answer_with_no_pending_approval_replies_and_skips_gate(self) -> None:
        host = _host()
        msg = InboundMessage(channel="slack", sender_id="alice", content="/approve", chat_id="C1", is_group=True)
        await host._handle_approval_command(msg, "allow_once")
        host._bus.publish_outbound.assert_awaited_once()
        host._gate.submit.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_reaction_with_no_pending_approval_is_dropped_without_a_reply(self) -> None:
        host = _host()
        await host._handle_approval_command(_reaction(sender_id="alice"), "allow_once")
        host._bus.publish_outbound.assert_not_awaited()
        host._gate.submit.assert_not_called()

    @pytest.mark.asyncio
    async def test_deny_with_reason_payload_includes_guidance(self) -> None:
        host, msg = self._setup()
        deny = DenyWithReason(reason="use HTTPS instead")
        await host._handle_approval_command(msg, deny)
        resume = host._gate.submit.call_args[0][0].resume_value
        decisions = resume["decisions"]
        assert decisions[0]["type"] == "reject"
        assert decisions[0]["guidance"] == "use HTTPS instead"
        assert "Denied via slack" in decisions[0]["feedback"]

    @pytest.mark.asyncio
    async def test_deny_reason_a_risk_rule_holds_is_not_relayed_and_the_approval_stays_pending(self) -> None:
        host, msg = self._setup()
        service = build_service_with_rules([API_KEY_RULE])
        service.record_hits = AsyncMock()  # type: ignore[method-assign]

        with patch("app.services.risk.detection.get_detection_service", return_value=service):
            await host._handle_approval_command(msg, DenyWithReason(reason=f"use {SECRET}"))

        host._gate.submit.assert_not_called()
        host._bus.publish_outbound.assert_awaited_once()
        assert SECRET not in host._bus.publish_outbound.call_args[0][0].content
        assert routing_session_key("slack", "C1") in host._pending_approvals
        host._bus.edit_channel_message.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_deny_with_reason_status_includes_reason(self) -> None:
        host, msg = self._setup()
        deny = DenyWithReason(reason="too dangerous")
        await host._handle_approval_command(msg, deny)
        edited_text = host._bus.edit_channel_message.call_args[0][3]
        assert "too dangerous" in edited_text

    @pytest.mark.asyncio
    async def test_approval_message_is_consumed_on_handle(self) -> None:
        host, msg = self._setup()
        key = routing_session_key("slack", "C1")
        await host._handle_approval_command(msg, "allow_once")
        assert key not in host._pending_approvals
        host._bus.edit_channel_message.assert_awaited_once()
