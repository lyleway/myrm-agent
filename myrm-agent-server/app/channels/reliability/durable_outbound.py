"""Durable outbound gate — disk persistence before IM channel sends.

Bridges MessageBus in-memory outbound queue with harness delivery storage so
process crashes between agent completion and platform delivery do not silently
drop final replies. Web/chat channels are excluded (SSE already durable).

[INPUT]
- myrm_agent_harness.infra.delivery.storage (POS: Delivery queue storage layer. Atomic writes; pending/attempting phase lifecycle.)
- channels.types::OutboundMessage (POS: outbound payload)
- channels.i18n::channel_t (POS: recovery marker i18n)

[OUTPUT]
- DurableOutboundGate: persist (degrades to an unpersisted send on storage failure) / mark_attempting / ack / recover / count_pending / track_enqueued / release_inflight
- OutboundPublisher: protocol of the queue front-end recovered deliveries are re-published into
- METADATA_DELIVERY_ID: internal metadata key for delivery correlation

[POS]
Server-layer reliability adapter. Keeps harness storage generic; wires business
MessageBus to disk-backed outbound obligation without a second queue subsystem.
"""

from __future__ import annotations

import dataclasses
import logging
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Protocol

from myrm_agent_harness.infra.delivery.storage import (
    QueuedDelivery,
    ack_delivery,
    generate_delivery_id,
    load_pending_deliveries,
    move_to_failed,
    save_delivery,
)

from app.channels.i18n import channel_t, get_locale_from_metadata
from app.channels.types import OutboundMessage

logger = logging.getLogger(__name__)

METADATA_DELIVERY_ID = "_durable_delivery_id"
METADATA_RECOVERED = "_durable_recovered"

_SKIP_CHANNELS = frozenset({"web", "chat", "silent"})

# A record that cannot be read is out of retries by definition; no dead-letter queue setting may reach this budget.
_NO_RETRIES_LEFT = sys.maxsize
_UNREADABLE_RECORD_ERROR = "The stored message could not be read"


class OutboundPublisher(Protocol):
    """Queue front-end that recovered deliveries are re-injected into (``MessageBus``)."""

    async def publish_outbound(self, msg: OutboundMessage, *, _skip_durable_persist: bool = False) -> None: ...

    def can_deliver(self, channel: str) -> bool:
        """Whether a delivery to ``channel`` could be attempted right now.

        Recovery only re-injects records whose channel can take a delivery. A record for an
        unregistered / disabled / stopped channel is retained on disk instead: re-injecting it
        would only make the dispatch loop release it again, so the idle-recovery poll would spin
        on the same record forever.
        """
        ...


class DurableOutboundGate:
    """Disk-backed outbound obligation gate for IM channels."""

    def __init__(self, base_dir: Path | None) -> None:
        self._base_dir = base_dir
        self._inflight_ids: set[str] = set()

    @property
    def base_dir(self) -> Path | None:
        return self._base_dir

    def is_enabled(self) -> bool:
        return self._base_dir is not None

    @staticmethod
    def is_durable_channel(channel: str) -> bool:
        return channel not in _SKIP_CHANNELS

    @staticmethod
    def get_delivery_id(msg: OutboundMessage) -> str | None:
        meta = msg.metadata
        if not isinstance(meta, dict):
            return None
        raw = meta.get(METADATA_DELIVERY_ID)
        return str(raw) if raw else None

    @staticmethod
    def is_recovered(msg: OutboundMessage) -> bool:
        meta = msg.metadata
        return isinstance(meta, dict) and bool(meta.get(METADATA_RECOVERED))

    async def prepare_enqueue(self, msg: OutboundMessage) -> OutboundMessage:
        """Persist outbound obligation before in-memory enqueue; a persistence failure degrades to an unpersisted send."""
        if not self.is_enabled() or not self.is_durable_channel(msg.channel):
            return msg
        if self.is_recovered(msg):
            return msg

        existing_id = self.get_delivery_id(msg)
        delivery_id = existing_id or generate_delivery_id(msg.channel, msg.recipient_id)

        delivery = QueuedDelivery(
            id=delivery_id,
            channel=msg.channel,
            recipient=msg.recipient_id,
            content=msg.to_dict(),
            enqueued_at=time.time(),
            priority=msg.priority.value,
            phase="pending",
        )
        try:
            await save_delivery(delivery, base_dir=self._base_dir)
        except Exception:
            # The disk record is a crash-recovery aid, not a precondition for sending: a full disk or an
            # unwritable directory must not turn every reply into an exception. The message goes out from
            # memory without a delivery id (so mark_attempting/ack stay no-ops) and is merely not recoverable.
            logger.warning(
                "Durable outbound persist failed for channel=%s; sending without a disk record",
                msg.channel,
                exc_info=True,
            )
            return msg

        meta = dict(msg.metadata) if isinstance(msg.metadata, dict) else {}
        meta[METADATA_DELIVERY_ID] = delivery_id
        return dataclasses.replace(msg, metadata=meta)

    def track_enqueued(self, msg: OutboundMessage) -> None:
        """Mark delivery as present in the in-memory outbound queue."""
        delivery_id = self.get_delivery_id(msg)
        if delivery_id:
            self._inflight_ids.add(delivery_id)

    def release_inflight(self, msg: OutboundMessage) -> None:
        """Release in-memory tracking so disk recovery can retry."""
        delivery_id = self.get_delivery_id(msg)
        if delivery_id:
            self._inflight_ids.discard(delivery_id)

    def retains(self, msg: OutboundMessage) -> bool:
        """True when a disk record keeps ``msg`` deliverable after its in-memory copy is dropped."""
        return self.is_enabled() and self.is_durable_channel(msg.channel) and self.get_delivery_id(msg) is not None

    async def persist_direct_send(self, msg: OutboundMessage) -> OutboundMessage:
        """Persist before a direct send path (send_tracked / cron / edit)."""
        return await self.prepare_enqueue(msg)

    async def mark_attempting(self, msg: OutboundMessage) -> None:
        """Mark delivery as in-flight before platform API call."""
        if not self.is_enabled() or not self.is_durable_channel(msg.channel):
            return

        delivery_id = self.get_delivery_id(msg)
        if not delivery_id:
            return

        from myrm_agent_harness.infra.delivery.cas_cancel import delivery_cas_lock

        async with delivery_cas_lock(delivery_id):
            pending = await load_pending_deliveries(base_dir=self._base_dir)
            existing = next((item for item in pending if item.id == delivery_id), None)
            enqueued_at = existing.enqueued_at if existing is not None else time.time()

            delivery = QueuedDelivery(
                id=delivery_id,
                channel=msg.channel,
                recipient=msg.recipient_id,
                content=msg.to_dict(),
                enqueued_at=enqueued_at,
                priority=msg.priority.value,
                phase="attempting",
            )
            await save_delivery(delivery, base_dir=self._base_dir)

    async def list_pending_records(self) -> list[QueuedDelivery]:
        """List disk-persisted pending deliveries when durable outbound is enabled."""
        if not self.is_enabled():
            return []
        return await load_pending_deliveries(base_dir=self._base_dir)

    async def cancel_if_pending(self, delivery_id: str) -> bool:
        """Atomically cancel a disk-pending delivery iff it is still in ``pending`` phase."""
        if not self.is_enabled():
            return False
        from myrm_agent_harness.infra.delivery.cas_cancel import cancel_delivery_if_pending

        cancelled = await cancel_delivery_if_pending(delivery_id, base_dir=self._base_dir)
        if cancelled:
            self._inflight_ids.discard(delivery_id)
        return cancelled

    async def ack(self, msg: OutboundMessage) -> None:
        """Remove persisted obligation after successful delivery."""
        if not self.is_enabled():
            return

        delivery_id = self.get_delivery_id(msg)
        if not delivery_id:
            return

        await ack_delivery(delivery_id, base_dir=self._base_dir)
        self._inflight_ids.discard(delivery_id)

    async def count_pending(self) -> int:
        """Return count of disk-persisted pending outbound deliveries."""
        if not self.is_enabled():
            return 0
        pending = await load_pending_deliveries(base_dir=self._base_dir)
        return len(pending)

    async def recover_into_bus(self, bus: OutboundPublisher) -> int:
        """Re-inject disk-pending deliveries into the in-memory outbound queue."""
        if not self.is_enabled():
            return 0

        pending = [item for item in await load_pending_deliveries(base_dir=self._base_dir) if item.id not in self._inflight_ids]
        if not pending:
            return 0

        recovered = 0
        for delivery in pending:
            if not self.is_durable_channel(delivery.channel):
                await ack_delivery(delivery.id, base_dir=self._base_dir)
                continue

            if not bus.can_deliver(delivery.channel):
                # Retain the obligation: the dispatch loop would only release a message whose channel
                # cannot take it, so re-injecting now would make the idle poll spin on the same record.
                # It stays pending until the channel is registered/enabled and recovery runs again.
                continue

            try:
                msg = self._delivery_to_outbound(delivery)
            except Exception:
                # A record that cannot be decoded can never become deliverable, and raising here would abort
                # every startup/enable recovery (and with it the gateway start) for all the healthy records.
                # The record is kept in the dead-letter directory (it may be the only copy of a reply someone is
                # waiting for), and the dead-letter queue reports it once as permanently failed.
                logger.error(
                    "Quarantining undecodable durable outbound record %s (channel=%s)",
                    delivery.id,
                    delivery.channel,
                    exc_info=True,
                )
                await move_to_failed(
                    replace(delivery, retry_count=_NO_RETRIES_LEFT, last_error=_UNREADABLE_RECORD_ERROR),
                    base_dir=self._base_dir,
                )
                continue
            await save_delivery(
                replace(delivery, phase="pending"),
                base_dir=self._base_dir,
            )
            await bus.publish_outbound(msg, _skip_durable_persist=True)
            recovered += 1

        if recovered:
            logger.info("Recovered %d durable outbound deliveries after restart", recovered)
        return recovered

    def _delivery_to_outbound(self, delivery: QueuedDelivery) -> OutboundMessage:
        msg = OutboundMessage.from_dict(delivery.content)
        meta = dict(msg.metadata) if isinstance(msg.metadata, dict) else {}
        meta[METADATA_DELIVERY_ID] = delivery.id
        meta[METADATA_RECOVERED] = True

        if delivery.phase == "attempting":
            locale = get_locale_from_metadata(meta)
            marker = channel_t(locale, "durable_outbound_recovered")
            msg = dataclasses.replace(msg, content=f"{marker}\n\n{msg.content}")

        return dataclasses.replace(msg, metadata=meta)
