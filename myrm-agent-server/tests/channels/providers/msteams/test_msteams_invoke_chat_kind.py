"""The kind of chat a Teams card click reports.

A click arrives as an ``invoke`` activity, apart from the ``message`` activities that carry the conversation kind into
the router. The router takes the reported kind for the session, the memory and the answer authority of the turn the
click starts, so a click in a group has to say so, and say it is addressed to the bot: a group admits only what
mentions it.
"""

from __future__ import annotations

import pytest

from app.channels.core.allow_policy import AllowPolicy
from app.channels.providers.msteams import MSTeamsChannel
from app.channels.types import InboundMessage


async def _clicked(conversation: dict[str, object]) -> InboundMessage:
    """The message the channel hands to its inbound handler for a click made in ``conversation``."""
    channel = MSTeamsChannel(app_id="test_app_id", app_password="test_app_password")
    received: list[InboundMessage] = []

    async def handler(msg: InboundMessage) -> None:
        received.append(msg)

    channel.set_inbound_handler(handler)
    channel._status = "running"
    await channel.handle_activity(
        {
            "type": "invoke",
            "id": "act-1",
            "from": {"id": "user_1"},
            "conversation": conversation,
            "value": {"quick_reply": "/approve"},
            "serviceUrl": "https://smba.trafficmanager.net/apis",
        }
    )
    assert len(received) == 1
    return received[0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("conversation", "is_group"),
    [
        pytest.param({"id": "conv_1", "isGroup": True, "conversationType": "groupChat"}, True, id="group-chat"),
        pytest.param({"id": "conv_1", "isGroup": True, "conversationType": "channel"}, True, id="team-channel"),
        pytest.param({"id": "conv_1", "isGroup": False, "conversationType": "personal"}, False, id="personal-chat"),
        pytest.param({"id": "conv_1"}, False, id="no-kind-given"),
    ],
)
async def test_a_card_click_reports_the_kind_of_the_conversation_it_was_made_in(
    conversation: dict[str, object], is_group: bool
) -> None:
    msg = await _clicked(conversation)

    assert msg.is_group is is_group
    assert msg.content == "/approve"


@pytest.mark.asyncio
async def test_a_card_click_in_a_group_passes_the_policy_that_admits_only_mentions() -> None:
    """The default policy admits a group message only when it mentions the bot; a click on the bot's own card does."""
    msg = await _clicked({"id": "conv_1", "isGroup": True, "conversationType": "groupChat"})

    assert msg.mentioned is True
    assert AllowPolicy().evaluate(msg) is None
