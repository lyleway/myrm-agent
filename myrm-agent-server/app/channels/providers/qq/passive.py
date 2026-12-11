"""Passive-reply ledger of the QQ Official Bot: which inbound message may still be answered, and with which ``msg_seq``.

QQ takes a reply that carries the ``msg_id`` of the inbound message it answers, for a fixed time and a fixed
number of replies, and rejects a repeated ``(msg_id, msg_seq)``. A reply without a usable ``msg_id`` is an active
message, which QQ judges by a different quota. The ledger books what every recent inbound message still allows, so
each reply can be sent in the right form instead of hanging on whichever id was remembered last.

[INPUT]
- (none)

[OUTPUT]
- PassiveTicket: the ``(msg_id, msg_seq)`` pair one passive reply carries
- PassiveLedger: bounded booking of the reply window and reply budget of recent inbound messages

[POS]
Pure bookkeeping without I/O; the clock is injectable. channel.py records inbound messages and claims the typing
slot, reply.py claims one ticket per reply part.
"""

from __future__ import annotations

import time
from collections import OrderedDict
from collections.abc import Callable, Iterator
from dataclasses import dataclass

_MINUTE = 60.0

# QQ counts the window from the event's own time and this process from the moment it decoded the event; the two
# differ by one gateway round trip. Closing the window this early keeps a reply from carrying an id QQ forgot.
_WINDOW_MARGIN_SECONDS = 2.0

_MAX_TRACKED_MESSAGES = 256


@dataclass(frozen=True, slots=True)
class PassiveRule:
    """What QQ grants for answering one inbound message."""

    window_seconds: float
    # None: the platform documents no count for this kind of chat.
    max_replies: int | None


# QQ Bot docs, "消息收发概述", table "被动消息". A group allows 50 replies when the bot's developer owns or
# administers the group; the runtime cannot learn that, so 5 is booked and QQ's own refusal covers the difference.
_RULES: dict[str, PassiveRule] = {
    "c2c": PassiveRule(60 * _MINUTE, 4),
    "group": PassiveRule(60 * _MINUTE, 5),
    "channel": PassiveRule(5 * _MINUTE, None),
}
_STRICTEST_RULE = _RULES["channel"]


@dataclass(frozen=True, slots=True)
class PassiveTicket:
    """The passive credential of one reply: the inbound message it answers and its sequence number."""

    chat_id: str
    msg_id: str
    msg_seq: int


@dataclass(slots=True)
class _Booking:
    rule: PassiveRule
    closes_at: float
    used: int = 0
    # QQ refused a reply on this message for time or count, whatever the ledger believed.
    spent: bool = False

    def budget_left(self) -> bool:
        return self.rule.max_replies is None or self.used < self.rule.max_replies

    def usable(self, now: float, reserve: int) -> bool:
        """Whether a reply may still be booked while keeping ``reserve`` replies for later."""
        if self.spent or now >= self.closes_at:
            return False
        return self.rule.max_replies is None or self.used + reserve < self.rule.max_replies


class PassiveLedger:
    """Reply window and reply budget of the most recent inbound messages, newest last."""

    def __init__(self, *, clock: Callable[[], float] = time.time, capacity: int = _MAX_TRACKED_MESSAGES) -> None:
        # Wall clock: QQ's window runs while the machine sleeps, a monotonic clock may not.
        self._clock = clock
        self._capacity = capacity
        self._bookings: OrderedDict[tuple[str, str], _Booking] = OrderedDict()

    def record_inbound(self, chat_id: str, chat_type: str, msg_id: str) -> None:
        """Book the window and budget of an inbound message; an unknown chat type gets the strictest rule."""
        key = (chat_id, msg_id)
        # QQ may push one event twice: the window keeps running from the first arrival.
        if not msg_id or key in self._bookings:
            return
        now = self._clock()
        rule = _RULES.get(chat_type, _STRICTEST_RULE)
        self._bookings[key] = _Booking(rule, now + rule.window_seconds - _WINDOW_MARGIN_SECONDS)
        if len(self._bookings) > self._capacity:
            self._make_room(now)

    def claim(self, chat_id: str, *, reply_to_id: str | None = None, reserve: int = 0) -> PassiveTicket | None:
        """Book one reply on the message it answers, or on the newest message of the chat that still allows one.

        ``reserve`` replies stay unbooked for later (an optional message must not take the last slots from the
        answer). Returns None when no message of the chat can be answered passively any more.
        """
        now = self._clock()
        for key in self._candidates(chat_id, reply_to_id):
            booking = self._bookings[key]
            if booking.usable(now, reserve):
                booking.used += 1
                return PassiveTicket(chat_id, key[1], booking.used)
        return None

    def renew(self, ticket: PassiveTicket) -> PassiveTicket | None:
        """The next sequence number of the same message, after QQ answered that this one was already taken."""
        booking = self._bookings.get((ticket.chat_id, ticket.msg_id))
        if booking is None or not booking.usable(self._clock(), 0):
            return None
        booking.used += 1
        return PassiveTicket(ticket.chat_id, ticket.msg_id, booking.used)

    def mark_spent(self, ticket: PassiveTicket) -> None:
        """QQ refused a reply on this message for time or count: nothing more is booked on it."""
        booking = self._bookings.get((ticket.chat_id, ticket.msg_id))
        if booking is not None:
            booking.spent = True

    def explain(self, chat_id: str, reply_to_id: str | None = None) -> str:
        """Why ``claim`` found nothing: the answer is a statement about the message the reply would have used."""
        key = next(self._candidates(chat_id, reply_to_id), None)
        if key is None:
            return "no inbound message of this chat is known to answer (a scheduled or delayed message)"
        booking = self._bookings[key]
        if booking.spent or not booking.budget_left():
            return "the reply budget of the inbound message it answers is used up"
        return "the reply window of the inbound message it answers has closed"

    def _candidates(self, chat_id: str, reply_to_id: str | None) -> Iterator[tuple[str, str]]:
        if reply_to_id and (chat_id, reply_to_id) in self._bookings:
            yield (chat_id, reply_to_id)
        for key in reversed(self._bookings):
            if key[0] == chat_id and key[1] != reply_to_id:
                yield key

    def _make_room(self, now: float) -> None:
        """Expired bookings go first, then the oldest, so the ledger never outgrows its capacity."""
        for key in [key for key, booking in self._bookings.items() if now >= booking.closes_at]:
            del self._bookings[key]
        while len(self._bookings) > self._capacity:
            self._bookings.popitem(last=False)
