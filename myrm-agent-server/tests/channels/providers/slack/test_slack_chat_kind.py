"""The kind of chat (direct message or group) that every Slack inbound path reports.

A reaction and a button click carry no ``channel_type``, and a ``message`` event names a group direct message
(``mpim``) apart from a channel, so the id of the conversation is the one thing every payload has: a direct message id
starts with ``D``, every other conversation is shared by several people. The router takes the reported kind for the
session, the memory and the answer authority of the turn the event starts.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from app.channels.types import InboundMessage
from tests.channels.providers.slack.support import make_channel

_DM = "D0123456789"
_CHANNEL = "C0123456789"
_PRIVATE_CHANNEL = "G0123456789"
_GROUP_DM = "G0987654321"


async def _emitted(event_data: dict[str, object]) -> InboundMessage:
    """The one message the channel hands to the router for ``event_data``."""
    channel = make_channel()
    emitted: list[InboundMessage] = []
    channel._emit_inbound = AsyncMock(side_effect=emitted.append)  # type: ignore[method-assign]
    await channel.handle_event(event_data)
    assert len(emitted) == 1
    return emitted[0]


def _message_event(channel_id: str, channel_type: str | None) -> dict[str, object]:
    event: dict[str, object] = {"type": "message", "user": "U_USER", "text": "hello", "channel": channel_id, "ts": "1234.5678"}
    if channel_type is not None:
        event["channel_type"] = channel_type
    return {"type": "event_callback", "event": event}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("channel_id", "channel_type", "is_group"),
    [
        pytest.param(_DM, "im", False, id="direct-message"),
        pytest.param(_DM, None, False, id="direct-message-without-channel-type"),
        pytest.param(_CHANNEL, "channel", True, id="public-channel"),
        pytest.param(_PRIVATE_CHANNEL, "group", True, id="private-channel"),
        pytest.param(_GROUP_DM, "mpim", True, id="group-direct-message"),
        pytest.param(_CHANNEL, None, True, id="channel-without-channel-type"),
    ],
)
async def test_a_typed_message_reports_the_kind_of_its_conversation(
    channel_id: str, channel_type: str | None, is_group: bool
) -> None:
    msg = await _emitted(_message_event(channel_id, channel_type))

    assert msg.is_group is is_group


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("channel_id", "is_group"),
    [
        pytest.param(_DM, False, id="direct-message"),
        pytest.param(_CHANNEL, True, id="channel"),
        pytest.param(_GROUP_DM, True, id="group-direct-message"),
    ],
)
async def test_a_reaction_reports_the_kind_of_the_conversation_it_was_made_in(channel_id: str, is_group: bool) -> None:
    msg = await _emitted(
        {
            "type": "event_callback",
            "event": {
                "type": "reaction_added",
                "user": "U_USER",
                "reaction": "+1",
                "item": {"type": "message", "channel": channel_id, "ts": "1234.5678"},
            },
        }
    )

    assert msg.is_group is is_group
    assert msg.mentioned is True, "a reaction to the bot's own card is addressed to the bot, in a direct message or a group"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("channel_id", "is_group"),
    [
        pytest.param(_DM, False, id="direct-message"),
        pytest.param(_CHANNEL, True, id="channel"),
        pytest.param(_GROUP_DM, True, id="group-direct-message"),
    ],
)
async def test_a_button_click_reports_the_kind_of_the_conversation_it_was_made_in(channel_id: str, is_group: bool) -> None:
    msg = await _emitted(
        {
            "type": "block_actions",
            "user": {"id": "U_USER", "name": "testuser"},
            "channel": {"id": channel_id},
            "actions": [{"action_id": "qr:Search for the latest news", "type": "button"}],
            "message": {"ts": "1234.5678"},
            "trigger_id": "T_TRIGGER",
        }
    )

    assert msg.is_group is is_group
    assert msg.mentioned is True, "a click on the bot's own button is addressed to the bot, in a direct message or a group"


@pytest.mark.asyncio
async def test_a_payload_that_names_no_conversation_counts_as_a_group() -> None:
    """A conversation that is not known to be a direct message must not get a direct message's standing."""
    msg = await _emitted(
        {
            "type": "block_actions",
            "user": {"id": "U_USER", "name": "testuser"},
            "actions": [{"action_id": "btn", "type": "button"}],
            "message": {"ts": "1234.5678"},
            "trigger_id": "T_TRIGGER",
        }
    )

    assert msg.is_group is True
