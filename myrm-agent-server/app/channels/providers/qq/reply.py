"""Sending the parts of one QQ reply: a passive reply while the ledger allows it, an active message otherwise.

Each part (a text chunk or an attachment) books its passive ticket once. A retry of the part sends the same
``(msg_id, msg_seq)`` again, so QQ's deduplication, not a second sequence number, decides whether the first attempt
already arrived. When QQ refuses the passive credential the part goes out once as an active message, and a refused
active message says why it was active instead of QQ's bare "no permission".

[INPUT]
- .api::QQClient, QQSendError, platform codes (POS: QQ HTTP layer)
- .passive::PassiveLedger, PassiveTicket (POS: booking of the passive reply window and budget)
- .helpers::sanitize_urls (POS: group messages must not carry a plain URL)
- channels.core.chunk_delivery::deliver_chunks (POS: ordered per-chunk delivery; a chunk after the first is retried alone)

[OUTPUT]
- ReplySender: delivers the text chunks and the attachments of one outbound message

[POS]
Outbound core of the QQ provider. channel.py renders the message and hands the chunks over.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from app.channels.core.chunk_delivery import ChunkChannel, deliver_chunks
from app.channels.types import MediaAttachment, OutboundMessage

from .api import ACTIVE_REFUSED_CODE, DUPLICATE_SEQ_CODE, PASSIVE_SPENT_CODES, QQClient, QQSendError
from .helpers import sanitize_urls
from .passive import PassiveLedger, PassiveTicket

logger = logging.getLogger(__name__)

# Sends the part with the given passive ticket, or as an active message without one.
_SendPart = Callable[[PassiveTicket | None], Awaitable[str | None]]


@dataclass(slots=True)
class _Part:
    """One piece of a reply, kept across its retries so that every attempt carries the same ticket."""

    ticket: PassiveTicket | None = None
    attempts: int = 0
    # Why the part is an active message; QQ's refusal of an active message does not say it.
    active_reason: str = ""


class ReplySender:
    """Delivers the text chunks and the attachments of one outbound message through the passive ledger."""

    def __init__(self, api: QQClient, ledger: PassiveLedger) -> None:
        self._api = api
        self._ledger = ledger

    async def send_text(self, channel: ChunkChannel, msg: OutboundMessage, chat_type: str, chunks: Sequence[str]) -> str | None:
        """Send the chunks in order; a chunk the channel retries keeps the sequence number it was given."""
        parts: dict[int, _Part] = {}

        async def send_chunk(chunk: str, index: int) -> str | None:
            text = sanitize_urls(chunk) if chat_type == "group" else chunk
            return await self._deliver(
                parts.setdefault(index, _Part()),
                msg,
                lambda ticket: self._api.send_text(msg.recipient_id, text, chat_type, ticket),
            )

        return await deliver_chunks(channel, chunks, send_chunk)

    async def send_attachment(self, msg: OutboundMessage, chat_type: str, attachment: MediaAttachment) -> str | None:
        """Upload first, so an upload QQ refuses does not spend a reply slot, then send the message that carries it."""
        file_info = await self._api.upload_media(msg.recipient_id, attachment, chat_type)
        return await self._deliver(
            _Part(),
            msg,
            lambda ticket: self._api.send_media(msg.recipient_id, file_info, chat_type, ticket),
        )

    async def _deliver(self, part: _Part, msg: OutboundMessage, send: _SendPart) -> str | None:
        is_retry = part.attempts > 0
        part.attempts += 1
        if not is_retry:
            part.ticket = self._ledger.claim(msg.recipient_id, reply_to_id=msg.reply_to_id)
            if part.ticket is None:
                part.active_reason = self._ledger.explain(msg.recipient_id, msg.reply_to_id)
                logger.info("QQChannel: sending an active message to %s: %s", msg.recipient_id, part.active_reason)
        ticket = part.ticket
        if ticket is None:
            return await self._send_active(part, send)
        try:
            return await send(ticket)
        except QQSendError as exc:
            if exc.platform_code in PASSIVE_SPENT_CODES:
                return await self._fall_back_to_active(part, ticket, exc, send)
            if exc.platform_code == DUPLICATE_SEQ_CODE:
                return await self._after_duplicate(part, ticket, exc, send, is_retry=is_retry)
            raise

    async def _fall_back_to_active(self, part: _Part, ticket: PassiveTicket, exc: QQSendError, send: _SendPart) -> str | None:
        """QQ refused the passive credential. That refusal published nothing, so one active message cannot repeat it."""
        self._ledger.mark_spent(ticket)
        part.ticket = None
        part.active_reason = f"QQ refused its passive credential (code {exc.platform_code})"
        logger.warning("QQChannel: %s; sending the reply as an active message", part.active_reason)
        return await self._send_active(part, send)

    async def _send_active(self, part: _Part, send: _SendPart) -> str | None:
        try:
            return await send(None)
        except QQSendError as exc:
            if exc.platform_code != ACTIVE_REFUSED_CODE:
                raise
            # QQ answers "no permission", which reads like a permission this chat was thought to grant; the reply
            # was active because it had no passive credential, and that is what the operator can act on.
            raise QQSendError(
                f"QQ refused an active message (code {exc.platform_code}); the reply was active because {part.active_reason}",
                status_code=exc.status_code,
                retriable=False,
                platform_code=exc.platform_code,
            ) from exc

    async def _after_duplicate(
        self, part: _Part, ticket: PassiveTicket, exc: QQSendError, send: _SendPart, *, is_retry: bool
    ) -> str | None:
        if is_retry:
            # An earlier attempt of this very part was accepted although its answer never arrived. QQ no longer
            # shows that message's id, but it is delivered and must not be sent again.
            return None
        # A first attempt that collides means the sequence number belongs to someone else: take the next one, once.
        fresh = self._ledger.renew(ticket)
        if fresh is None:
            raise exc
        part.ticket = fresh
        return await send(fresh)
