"""Group context buffer: the chatter a group's next trigger turn receives as context.

Non-trigger group messages are kept per chat, keyed by channel and chat_id, until a trigger drains them into
InboundMessage.context_messages. Each message is identified by its ledger row id, so the persisted ledger and the
in-memory copy describe the same messages, and a message reaches a turn at most once per process.

[INPUT]
- channels.types::ContextEntry (POS: Non-trigger message metadata with sender/content/timestamp.)
- channels.routing.channel_data_plane::ChannelDataPlaneService (POS: persisted inbound/outbound channel history)

[OUTPUT]
- GroupContextBuffer: per-chat ring buffer with time-based expiry
- GroupContextBuffer.drain_async: ledger rows plus the buffered messages whose rows are not visible yet
- GroupContextBuffer.forget: drops the buffered messages and hand-out records of a channel or of one chat

[POS]
Group chat context accumulation. append() records non-trigger chatter in memory; drain_async() takes it back for the
next trigger turn, reading the ledger and adding the buffered messages the ledger does not contain. A message whose row
is still being written is therefore handed out from memory, and the row is skipped when it lands.
"""

from __future__ import annotations

import time
import uuid
from collections import deque
from collections.abc import Iterable
from datetime import datetime, timezone

from app.channels.types import ContextEntry

_DEFAULT_MAX_PER_GROUP = 20
_DEFAULT_MAX_AGE_SECONDS = 3600.0

# Chat ids are unique only within a channel, so every key carries the channel as well.
_ChatKey = tuple[str, str]


class GroupContextBuffer:
    """Per-chat buffer of non-trigger messages and the ids of the messages already handed to a turn.

    Entries expire after ``max_age_seconds``; a chat keeps its newest ``max_per_group`` entries.
    Timestamps are epoch seconds, the same clock as the ledger rows they are compared with.

    Thread-safety: not required — all access is from the single-threaded
    asyncio event loop via AgentRouter.
    """

    __slots__ = ("_handed", "_last_sweep", "_max_age", "_max_per_group", "_store")

    def __init__(
        self,
        max_per_group: int = _DEFAULT_MAX_PER_GROUP,
        max_age_seconds: float = _DEFAULT_MAX_AGE_SECONDS,
    ) -> None:
        # chat -> buffered (message id, entry) pairs that no turn has taken yet
        self._store: dict[_ChatKey, deque[tuple[str, ContextEntry]]] = {}
        # chat -> {message id: timestamp} of the messages a turn has taken
        self._handed: dict[_ChatKey, dict[str, float]] = {}
        self._last_sweep = 0.0
        self._max_per_group = max_per_group
        self._max_age = max_age_seconds

    def append(self, channel: str, chat_id: str, entry: ContextEntry, message_id: str | None = None) -> None:
        """Store a non-trigger message for later context injection.

        ``message_id`` is the message's ledger row id; an entry without one gets a process-unique id.
        """
        now = time.time()
        key = (channel, chat_id)
        buf = self._store.get(key)
        if buf is None:
            buf = deque(maxlen=self._max_per_group)
            self._store[key] = buf
        buf.append((message_id or uuid.uuid4().hex, entry))
        self._sweep_if_due(now)

    async def drain_async(self, channel: str, chat_id: str) -> tuple[ContextEntry, ...]:
        """Take the chat's context: the ledger rows, plus the buffered messages whose rows the read did not return.

        A buffered message whose row is still being written is handed out from memory; its row is skipped once it lands.
        """
        from app.channels.routing.channel_data_plane import ChannelDataPlaneService

        key = (channel, chat_id)
        now = time.time()
        rows = await ChannelDataPlaneService.get_recent_context_entries(
            channel=channel,
            chat_id=chat_id,
            limit=self._max_per_group,
            since=datetime.fromtimestamp(now - self._max_age, tz=timezone.utc),
        )
        ledger_ids = {message_id for message_id, _ in rows}
        unwritten = [(message_id, entry) for message_id, entry in self._store.pop(key, ()) if message_id not in ledger_ids]
        return self._hand_out(key, [*rows, *unwritten], now)

    def forget(self, channel: str, chat_id: str | None = None) -> None:
        """Drop the buffered messages and hand-out records of one chat, or of every chat of the channel.

        Clearing a channel's ledger rows calls this, so the in-memory copies never outlive the rows they mirror.
        """

        def in_scope(key: _ChatKey) -> bool:
            return key[0] == channel and (chat_id is None or key[1] == chat_id)

        self._store = {key: buf for key, buf in self._store.items() if not in_scope(key)}
        self._handed = {key: handed for key, handed in self._handed.items() if not in_scope(key)}

    def _hand_out(self, key: _ChatKey, candidates: Iterable[tuple[str, ContextEntry]], now: float) -> tuple[ContextEntry, ...]:
        """Return the unexpired candidates no turn has taken yet, oldest first, and record them as taken."""
        cutoff = now - self._max_age
        handed = self._handed.setdefault(key, {})
        _prune_handed(handed, cutoff)
        fresh: list[ContextEntry] = []
        for message_id, entry in candidates:
            if entry.timestamp < cutoff or message_id in handed:
                continue
            handed[message_id] = entry.timestamp
            fresh.append(entry)
        if not handed:
            del self._handed[key]
        fresh.sort(key=lambda entry: entry.timestamp)
        return tuple(fresh)

    def _sweep_if_due(self, now: float) -> None:
        """Release what has expired in every chat, at most once per expiry window.

        A chat that stops chattering is never drained again, so without this sweep its buffered messages and hand-out
        records would live as long as the process. Anything older than the window can never be handed out again, so
        dropping it changes nothing a turn receives.
        """
        if now - self._last_sweep < self._max_age:
            return
        self._last_sweep = now
        cutoff = now - self._max_age
        for key in list(self._store):
            buf = self._store[key]
            while buf and buf[0][1].timestamp < cutoff:
                buf.popleft()
            if not buf:
                del self._store[key]
        for key in list(self._handed):
            handed = self._handed[key]
            _prune_handed(handed, cutoff)
            if not handed:
                del self._handed[key]


def _prune_handed(handed: dict[str, float], cutoff: float) -> None:
    """Forget hand-out records older than the window: their messages are filtered out by age, so the records are unused."""
    for message_id in [message_id for message_id, stamp in handed.items() if stamp < cutoff]:
        del handed[message_id]
