"""Tests for RouterStreamMixin: interactive progress prompts."""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.channels.routing.router_stream import RouterStreamMixin
from app.channels.types import ProgressUpdate, QuickReply
from app.channels.types.messages import InboundMessage, OutboundMessage


class DummyRouter(RouterStreamMixin):
    def __init__(self, bus: AsyncMock) -> None:
        self._bus = bus


@pytest.fixture
def mock_bus() -> AsyncMock:
    bus = AsyncMock()
    bus.get_channel = MagicMock(return_value=None)
    return bus


@pytest.fixture
def stream_handler(mock_bus: AsyncMock) -> DummyRouter:
    return DummyRouter(mock_bus)


_MSG = InboundMessage(channel="telegram", chat_id="-100123456789", sender_id="123", content="/test", is_group=False)


# ---------------------------------------------------------------------------
# _send_interactive_progress
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_send_interactive_progress_preserves_thread_id(stream_handler: DummyRouter, mock_bus: AsyncMock) -> None:
    msg = dataclasses.replace(
        _MSG,
        is_group=True,
        thread_id="456",
        message_id="789",
        metadata={"message_id": "789"},
    )
    progress = ProgressUpdate(label="Working...")

    await stream_handler._send_interactive_progress(msg, "-100123456789", progress)

    mock_bus.send_tracked.assert_called_once()
    outbound_msg: OutboundMessage = mock_bus.send_tracked.call_args[0][0]

    assert outbound_msg.thread_id == "456"
    assert outbound_msg.reply_to_id == "789"
    assert outbound_msg.content == "Working..."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({}, id="owner-dm"),
        pytest.param({"is_group": True}, id="group"),
        pytest.param({"user_id": "guest_42"}, id="guest-dm"),
    ],
)
async def test_the_approval_prompt_carries_no_credential_even_when_the_instance_has_a_public_address(
    stream_handler: DummyRouter,
    mock_bus: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
    overrides: dict[str, object],
) -> None:
    """Everyone who can read the chat can read the prompt: only the answer buttons may travel with it."""

    async def _public_base(fallback: str = "") -> str:
        return "https://abc.trycloudflare.com"

    monkeypatch.setattr("app.core.infra.ingress.resolve_public_link_base", _public_base)
    approve = QuickReply(label="Allow once", text="/approve", required=True)
    progress = ProgressUpdate(label="Approve tool call?", quick_replies=(approve,), session_key="telegram:dm:123")

    await stream_handler._send_interactive_progress(dataclasses.replace(_MSG, **overrides), "chat-1", progress)

    outbound_msg: OutboundMessage = mock_bus.send_tracked.call_args[0][0]
    assert outbound_msg.quick_replies == (approve,)
    assert not outbound_msg.components
    assert "://" not in repr(outbound_msg)


def _reaction_capable(mock_bus: AsyncMock) -> None:
    mock_bus.get_channel = MagicMock(return_value=SimpleNamespace(capabilities=SimpleNamespace(reactions=True)))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locale", "once", "always"),
    [
        pytest.param("en", "Allow once", "Allow always", id="en"),
        pytest.param("zh-CN", "允许一次", "永久允许", id="zh-CN"),
    ],
)
@pytest.mark.parametrize(
    ("overrides", "offers_always"),
    [pytest.param({}, True, id="direct-chat"), pytest.param({"is_group": True}, False, id="group")],
)
async def test_the_reaction_hint_offers_always_only_where_an_always_answer_is_saved(
    stream_handler: DummyRouter,
    mock_bus: AsyncMock,
    locale: str,
    once: str,
    always: str,
    overrides: dict[str, object],
    offers_always: bool,
) -> None:
    """An always-answer from a group approves once, so a group's card does not offer it; the hint speaks the chat's language."""
    _reaction_capable(mock_bus)
    msg = dataclasses.replace(_MSG, metadata={"locale": locale}, **overrides)

    await stream_handler._send_interactive_progress(msg, "chat-1", ProgressUpdate(label="Approve tool call?"))

    content: str = mock_bus.send_tracked.call_args[0][0].content
    assert content.startswith("Approve tool call?\n\n")
    assert "\U0001f44d" in content and once in content
    assert "\U0001f44e" in content
    assert ("\u267e" in content) is offers_always
    assert (always in content) is offers_always


@pytest.mark.asyncio
async def test_a_channel_without_reactions_gets_no_hint(stream_handler: DummyRouter, mock_bus: AsyncMock) -> None:
    await stream_handler._send_interactive_progress(_MSG, "chat-1", ProgressUpdate(label="Approve tool call?"))

    assert mock_bus.send_tracked.call_args[0][0].content == "Approve tool call?"
