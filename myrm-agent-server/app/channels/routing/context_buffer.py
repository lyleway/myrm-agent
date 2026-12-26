"""Group context buffer: the chatter a group's next trigger turn receives as context.

Non-trigger group messages are kept per chat_id until a trigger drains them into InboundMessage.context_messages.
Each message is identified by its ledger row id, so the persisted ledger and the in-memory copy describe the same
messages, and a message reaches a turn at most once per process.

[INPUT]
- channels.types::ContextEntry (POS: Non-trigger message metadata with sender/content/timestamp.)
- channels.routing.channel_data_plane::ChannelDataPlaneService (POS: persisted inbound/outbound channel history)

[OUTPUT]
- GroupContextBuffer: per-group ring buffer with time-based expiry
- GroupContextBuffer.drain_async: ledger rows plus the buffered messages whose rows are not visible yet

[POS]
Group chat context accumulation. append() records non-trigger chatter in memory; drain() takes it back for the next
trigger turn; drain_async() reads the ledger and adds the buffered messages the ledger does not contain. A message
whose row is still being written is therefore handed out from memory, and the row is skipped when it lands.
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


class GroupContextBuffer:
    """Per-group buffer of non-trigger messages and the ids of the messages already handed to a turn.

    Entries expire after ``max_age_seconds``; a group keeps its newest ``max_per_group`` entries.
    Timestamps are epoch seconds, the same clock as the ledger rows they are compared with.

    Thread-safety: not required — all access is from the single-threaded
    asyncio event loop via AgentRouter.
    """

    __slots__ = ("_handed", "_max_age", "_max_per_group", "_store")

    def __init__(
        self,
        max_per_group: int = _DEFAULT_MAX_PER_GROUP,
        max_age_seconds: float = _DEFAULT_MAX_AGE_SECONDS,
    ) -> None:
        # chat_id -> buffered (message id, entry) pairs that no turn has taken yet
        self._store: dict[str, deque[tuple[str, ContextEntry]]] = {}
        # chat_id -> {message id: receipt time} of the messages a turn has taken
        self._handed: dict[str, dict[str, float]] = {}
        self._max_per_group = max_per_group
        self._max_age = max_age_seconds

    def append(self, chat_id: str, entry: ContextEntry, message_id: str | None = None) -> None:
        """Store a non-trigger message for later context injection.

        ``message_id`` is the message's ledger row id; an entry without one gets a process-unique id.
        """
        buf = self._store.get(chat_id)
        if buf is None:
            buf = deque(maxlen=self._max_per_group)
            self._store[chat_id] = buf
        buf.append((message_id or uuid.uuid4().hex, entry))

    def drain(self, chat_id: str) -> tuple[ContextEntry, ...]:
        """Take the unexpired messages buffered for a group, in-memory only; each is handed out once."""
        return self._hand_out(chat_id, self._store.pop(chat_id, ()), time.time())

    async def drain_async(self, channel: str, chat_id: str) -> tuple[ContextEntry, ...]:
        """Take the group's context: the ledger rows, plus the buffered messages whose rows the read did not return.

        A buffered message whose row is still being written is handed out from memory; its row is skipped once it lands.
        """
        from app.channels.routing.channel_data_plane import ChannelDataPlaneService

        now = time.time()
        rows = await ChannelDataPlaneService.get_recent_context_entries(
            channel=channel,
            chat_id=chat_id,
            limit=self._max_per_group,
            since=datetime.fromtimestamp(now - self._max_age, tz=timezone.utc),
        )
        ledger_ids = {message_id for message_id, _ in rows}
        unwritten = [(message_id, entry) for message_id, entry in self._store.pop(chat_id, ()) if message_id not in ledger_ids]
        return self._hand_out(chat_id, [*rows, *unwritten], now)

    def clear(self, chat_id: str) -> None:
        """Forget a group's buffered messages and the ones already handed out (e.g. when group is disabled)."""
        self._store.pop(chat_id, None)
        self._handed.pop(chat_id, None)

    def clear_all(self) -> None:
        """Clear all buffers (e.g. on shutdown)."""
        self._store.clear()
        self._handed.clear()

    def _hand_out(self, chat_id: str, candidates: Iterable[tuple[str, ContextEntry]], now: float) -> tuple[ContextEntry, ...]:
        """Return the unexpired candidates no turn has taken yet, oldest first, and record them as taken.

        Records older than the expiry are pruned: a message that old is outside every read window, so it can never
        come back and the record is no longer needed.
        """
        cutoff = now - self._max_age
        handed = self._handed.setdefault(chat_id, {})
        for message_id in [message_id for message_id, receipt in handed.items() if receipt < cutoff]:
            del handed[message_id]
        fresh: list[ContextEntry] = []
        for message_id, entry in candidates:
            if entry.timestamp < cutoff or message_id in handed:
                continue
            handed[message_id] = entry.timestamp
            fresh.append(entry)
        if not handed:
            del self._handed[chat_id]
        fresh.sort(key=lambda entry: entry.timestamp)
        return tuple(fresh)
