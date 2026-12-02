"""Builders for the router's open approval requests and the router around them, shared by the channel routing tests."""

from __future__ import annotations

import asyncio
import dataclasses
import itertools
from collections.abc import AsyncIterator
from typing import Protocol
from unittest.mock import AsyncMock, MagicMock

from app.channels.routing.pending_approvals import PendingApproval, PendingApprovals
from app.channels.routing.router import AgentRouter
from app.channels.routing.router_models import _ActiveTask
from app.channels.types import InboundMessage


class ScriptedAgent(Protocol):
    """The executor side of a router test: what ``execute_stream`` yields for each message it is given."""

    def execute_stream(self, msg: InboundMessage, user_id: str, **kwargs: object) -> AsyncIterator[object]: ...


def inbound_message(content: str = "build it", *, locale: str = "en", group: bool = False) -> InboundMessage:
    """A message of user ``u1`` in chat ``c1`` of the ``telegram`` channel, forwarded by the control plane.

    The router takes the identity it carries as resolved, so a test needs no pairing or policy behind the router.
    """
    return InboundMessage(
        channel="telegram",
        sender_id="u1",
        chat_id="c1",
        content=content,
        user_id="u1",
        is_group=group,
        message_id="m1",
        metadata={"locale": locale, "trusted_inbound": "control_plane"},
    )


def router_with_agent(agent: ScriptedAgent | None = None, *, record_resumes: bool = False) -> tuple[AgentRouter, MagicMock]:
    """A real router; with ``record_resumes`` its gate only records the messages it is asked to run."""
    bus = MagicMock()
    bus.consume_inbound = AsyncMock(side_effect=TimeoutError)
    bus.publish_outbound = AsyncMock()
    bus.edit_channel_message = AsyncMock(return_value=True)
    bus.send_tracked = AsyncMock(return_value="prompt-1")
    bus.get_channel = MagicMock(return_value=None)
    executor = MagicMock()
    executor.execute_stream = agent.execute_stream if agent is not None else None
    router = AgentRouter(bus=bus, pairing_store=MagicMock(), agent_executor=executor)
    router._resolve_topic = AsyncMock(return_value=None)
    if record_resumes:
        router._gate.submit = MagicMock()
    return router, bus


def said_by(bus: MagicMock) -> list[str]:
    """The texts the bot sent as new messages, in order."""
    return [call.args[0].content for call in bus.publish_outbound.call_args_list]


def asked_in(
    channel: str = "telegram",
    chat_id: str = "c1",
    *,
    thread_id: str | None = None,
    sender_id: str = "u1",
    user_id: str = "u1",
    card_message_id: str = "card-1",
    is_group: bool = False,
    locale: str = "en",
) -> PendingApproval:
    """The approval a turn of ``chat_id`` asked, as the router keeps it."""
    message = InboundMessage(
        channel=channel,
        sender_id=sender_id,
        content="run the build",
        chat_id=chat_id,
        thread_id=thread_id,
        is_group=is_group,
        metadata={"locale": locale},
    )
    return PendingApproval(card_message_id=card_message_id, message=message, user_id=user_id)


def finished_turn(requester_id: str = "u1", *, channel: str = "telegram", chat_id: str = "c1") -> _ActiveTask:
    """The registry entry of a turn started by ``requester_id`` that has finished: it stays while its approval is open."""
    loop = asyncio.new_event_loop()
    try:
        done = loop.create_future()
        done.set_result(None)
    finally:
        loop.close()
    return _ActiveTask(
        task=done,
        cancel_token=MagicMock(),
        channel=channel,
        chat_id=chat_id,
        placeholder_id=None,
        started_at=0.0,
        requester_id=requester_id,
    )


def empty_registry() -> PendingApprovals:
    """A registry whose expiry reports go nowhere."""
    return PendingApprovals(on_expire=AsyncMock())


def waiting(state_key: str, card_message_id: str = "card-1") -> PendingApprovals:
    """A registry in which the chat behind ``state_key`` waits on an approval without a time limit."""
    registry = empty_registry()
    channel, _, chat_id = state_key.partition(":")
    registry.register(state_key, asked_in(channel, chat_id, card_message_id=card_message_id), None)
    return registry


# The chat every helper below speaks in: chat ``c1`` of the ``telegram`` channel, whose approval card is ``CARD_ID``.
CHAT_KEY = "telegram:c1"
CARD_ID = "card-1"
_message_ids = itertools.count(1)


def router_waiting_on(
    asked_by: str = "alice", *, group: bool = True, card_message_id: str = CARD_ID
) -> tuple[AgentRouter, MagicMock]:
    """A real router whose chat ``c1`` waits on an approval that ``asked_by`` asked, as a finished turn leaves it.

    ``card_message_id`` is the id of the approval card, ``""`` for a channel that returned none.
    """
    router, bus = router_with_agent(record_resumes=True)
    asked = asked_in(sender_id=asked_by, user_id=asked_by, is_group=group, card_message_id=card_message_id)
    router._pending_approvals.register(CHAT_KEY, asked, None)
    router._active_tasks[CHAT_KEY] = finished_turn(asked_by)
    return router, bus


def answer_from(sender: str, text: str, *, group: bool = True) -> InboundMessage:
    """``text`` as ``sender`` writes it in chat ``c1``."""
    message = inbound_message(text, group=group)
    return dataclasses.replace(message, sender_id=sender, message_id=f"m{next(_message_ids)}")


def reaction_from(sender: str, emoji: str, *, group: bool = True) -> InboundMessage:
    """``emoji`` as ``sender`` reacts with it to the approval card."""
    message = answer_from(sender, emoji, group=group)
    return dataclasses.replace(message, metadata={**message.metadata, "reaction": True, "target_message_id": CARD_ID})


async def route_answer(router: AgentRouter, msg: InboundMessage) -> None:
    """Route ``msg`` and let the approval handler task that the claim step starts run to its end."""
    await router._dispatch_inbound_message(msg)
    handlers = [t for t in asyncio.all_tasks() if getattr(t.get_coro(), "__qualname__", "").endswith("_handle_approval_command")]
    await asyncio.gather(*handlers)
