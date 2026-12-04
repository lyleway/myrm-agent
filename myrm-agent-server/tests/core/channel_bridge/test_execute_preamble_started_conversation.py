"""A conversation the person opened on request is a deliberate blank start: nothing is backfilled and no reset is announced.

A key with a reset epoch and no history is a cold start the executor fills with the platform's recent messages and, when the
person asked for it, announces as a reset. The conversation of ``/new`` is empty on purpose, and the messages it would be
filled with belong to the conversation the person chose to leave.

The reset note leads the user's text, but a skill-bound command's leading ``[use skill]`` tag stays in front of it: the
agent honours the tag only at the very start of the text.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.agent.skill_agent.skill_reference import parse_use_tag

from app.channels.types import InboundMessage, ProgressUpdate
from app.core.channel_bridge.agent_executor.execute_preamble.session import ChannelSessionContext, resolve_channel_session_context
from app.core.channel_bridge.agent_executor.helpers import build_channel_inbound_query
from app.core.utils.delivery_provenance import apply_general_agent_pipeline_banner

_SESSION = "app.core.channel_bridge.agent_executor.execute_preamble.session"
_EPOCH_KEY = "telegram:dm:user-1:e=2026-01-01"
_STARTED_KEY = "telegram:dm:user-1:e=s20260101T120000"
_PEOPLE: dict[str, dict[str, object]] = {
    "daily": {"sessionPolicy": {"mode": "daily", "dailyResetHour": 4, "notifyOnReset": True}},
    "idle": {"sessionPolicy": {"mode": "idle", "idleMinutes": 120, "notifyOnReset": True}},
}
_BOTH_POLICIES = pytest.mark.parametrize("person", _PEOPLE.values(), ids=_PEOPLE.keys())


async def _preamble_of_an_empty_chat(
    session_key: str, person: dict[str, object], query: str | list[dict[str, object]] = "hi"
) -> tuple[ChannelSessionContext, AsyncMock]:
    """The preamble of a first message (``query``) that resolves to ``session_key``, whose chat holds no history; and the backfill."""
    backfill = AsyncMock()
    msg = InboundMessage(channel="telegram", sender_id="user-1", content="hi", metadata={"locale": "en"})
    with (
        patch(f"{_SESSION}.resolve_session_key", new=AsyncMock(return_value=session_key)),
        patch(f"{_SESSION}._detect_cold_start", new=AsyncMock(return_value=True)),
        patch(f"{_SESSION}.maybe_backfill_channel_history", new=backfill),
        patch(f"{_SESSION}.persist_and_load_history", new=AsyncMock(return_value=("chat-1", []))),
    ):
        context = await resolve_channel_session_context(
            MagicMock(),
            msg,
            query=query,
            is_resume=False,
            topic_context=None,
            resolved_agent_id=None,
            resolved_profile=None,
            personal_settings_dict=person,
        )
    return context, backfill


@pytest.mark.asyncio
@_BOTH_POLICIES
async def test_an_epoch_key_without_history_is_a_cold_start_that_is_backfilled_and_announced(person: dict[str, object]) -> None:
    context, backfill = await _preamble_of_an_empty_chat(_EPOCH_KEY, person)

    [backfill_call] = backfill.await_args_list
    assert backfill_call.kwargs["is_cold_start"] is True
    assert context.session_was_auto_reset is True
    assert [type(event) for event in context.pre_events] == [ProgressUpdate]
    assert isinstance(context.query, str) and context.query.startswith("[System note") and context.query.endswith("hi")


@pytest.mark.asyncio
@_BOTH_POLICIES
async def test_a_conversation_opened_on_request_is_neither_backfilled_nor_announced(person: dict[str, object]) -> None:
    context, backfill = await _preamble_of_an_empty_chat(_STARTED_KEY, person)

    [backfill_call] = backfill.await_args_list
    assert backfill_call.kwargs["is_cold_start"] is False
    assert context.session_was_auto_reset is False
    assert context.pre_events == ()
    assert context.query == "hi"


def _turn_the_agent_receives(context: ChannelSessionContext) -> object:
    """The user turn after the pipeline's own delivery banner: what the agent's ``[use skill]`` detection reads."""
    return apply_general_agent_pipeline_banner(context.query, channel_name="telegram")


@pytest.mark.asyncio
@_BOTH_POLICIES
@pytest.mark.parametrize(
    ("content", "spoken"),
    [("[use my-skill] what changed?", "what changed?"), ("[use my-skill]", "")],
    ids=["with text", "bare command"],
)
async def test_a_skill_command_on_a_fresh_conversation_still_starts_with_its_tag(
    person: dict[str, object], content: str, spoken: str
) -> None:
    query = build_channel_inbound_query(InboundMessage(channel="telegram", sender_id="user-1", content=content))

    context, _ = await _preamble_of_an_empty_chat(_EPOCH_KEY, person, query=query)

    assert context.session_was_auto_reset is True
    turn = _turn_the_agent_receives(context)
    assert isinstance(turn, str)
    invocation = parse_use_tag(turn)
    assert invocation is not None
    assert invocation.references == ("my-skill",)
    assert "[System note" in invocation.text
    assert invocation.text.endswith(spoken)


@pytest.mark.asyncio
async def test_a_skill_command_with_an_attachment_on_a_fresh_conversation_keeps_its_tag_in_the_first_text_block() -> None:
    message = InboundMessage(
        channel="telegram",
        sender_id="user-1",
        content="[use my-skill] describe this",
        metadata={"image_data_list": [{"data_url": "data:image/png;base64,AAAA"}]},
    )
    query = build_channel_inbound_query(message)
    assert isinstance(query, list)
    first_block_before = dict(query[0])

    context, _ = await _preamble_of_an_empty_chat(_EPOCH_KEY, _PEOPLE["daily"], query=query)

    turn = _turn_the_agent_receives(context)
    assert isinstance(turn, list)
    assert [block["type"] for block in turn] == ["text", "image_url"]
    invocation = parse_use_tag(str(turn[0]["text"]))
    assert invocation is not None
    assert invocation.references == ("my-skill",)
    assert "[System note" in invocation.text and invocation.text.endswith("describe this")
    assert query[0] == first_block_before


@pytest.mark.asyncio
async def test_the_reset_note_joins_the_first_text_block_of_a_message_with_an_attachment_and_heads_one_without_text() -> None:
    image: dict[str, object] = {"type": "image_url", "image_url": {"url": "data:,x"}}
    with_text: list[dict[str, object]] = [{"type": "text", "text": "describe this"}, image]
    images_only: list[dict[str, object]] = [image]

    joined, _ = await _preamble_of_an_empty_chat(_EPOCH_KEY, _PEOPLE["daily"], query=with_text)
    headed, _ = await _preamble_of_an_empty_chat(_EPOCH_KEY, _PEOPLE["daily"], query=images_only)

    assert isinstance(joined.query, list) and [block["type"] for block in joined.query] == ["text", "image_url"]
    assert str(joined.query[0]["text"]).startswith("[System note") and str(joined.query[0]["text"]).endswith("describe this")
    assert isinstance(headed.query, list) and [block["type"] for block in headed.query] == ["text", "image_url"]
    assert str(headed.query[0]["text"]).startswith("[System note")
