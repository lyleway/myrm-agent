"""VoiceCallChannel reads its text aloud, so the outbound downgrade writes no link into it."""

from __future__ import annotations

import json
import time
from unittest.mock import AsyncMock

import pytest

from app.channels.core.outbound_prepare import prepare_outbound
from app.channels.providers.voice_channel import VoiceCallChannel
from app.channels.types import ActionButton, OutboundMessage


def test_declares_that_voice_text_is_read_aloud() -> None:
    assert VoiceCallChannel.capabilities.spoken is True


@pytest.mark.asyncio
async def test_a_link_button_is_not_read_aloud() -> None:
    """The hand-off button reaches the call as a link button; its URL must not become speech."""
    channel = VoiceCallChannel(account_sid="AC_test_sid", auth_token="test_auth_token")
    send_fn = AsyncMock()
    channel._active_calls["CA123"] = (send_fn, time.monotonic())
    link = ActionButton(label="Continue in browser", action_id="web:continue_chat", url="https://example.com/chat-1")
    msg = OutboundMessage(channel="voice", recipient_id="CA123", content="Done.", user_id="system", components=((link,),))

    await channel.send(prepare_outbound(msg, channel.capabilities, channel_name=channel.name))

    assert json.loads(send_fn.call_args[0][0])["token"] == "Done."
