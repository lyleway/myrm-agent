"""Unified Waiting view and atomic CAS cancel for queued outbound messages.

[INPUT]
- services.approvals.registry::ApprovalRegistry.find_pending_outbound_drafts (POS: the draft staging queue)
- channels.reliability.durable_outbound::DurableOutboundGate (POS: the durable delivery queue)
- app.database.models.approval::ApprovalRecord (POS: staged outbound_draft records)

[OUTPUT]
- WaitingEntry: one row in the unified view — kind (draft|delivery|timer), source_id, status, target, summary
- list_waiting: read-only aggregation of the three pending sources; does not change any storage
- cancel_outbound: atomic CAS cancel — only when the record has not entered the irreversible send commit
  phase; returns exactly one of (cancelled, already_sent_lost_race), never both or neither

[POS]
The three sources keep their own storage; this module only reads them for the view and arbitrates
the cancel-vs-send race atomically. The cancel targets only the delivery queue and staged drafts —
timers are read-only in this view (their cancellation goes through the timer scheduler, not here).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

logger = logging.getLogger(__name__)


class WaitingKind(str, Enum):
    DRAFT = "draft"
    DELIVERY = "delivery"
    TIMER = "timer"


class CancelOutcome(str, Enum):
    """Exactly one of these — never both, never neither. The race has a winner."""

    CANCELLED = "cancelled"
    ALREADY_SENT_LOST_RACE = "already_sent_lost_race"


@dataclass(frozen=True, slots=True)
class WaitingEntry:
    """One item the user or agent is waiting on: a staged draft, a queued delivery, a triggered timer."""

    kind: WaitingKind
    source_id: str  # approval_id for drafts, message_id for deliveries, timer_key for timers
    status: str  # PENDING_HUMAN_RELEASE, ATTEMPTING, PENDING, FIRED, CANCELLED
    target: str  # recipient or channel identity
    summary: str  # first N chars of the content (already redacted)
    created_at: str


def list_waiting(
    *,
    pending_drafts: list[tuple[str, str, str, str]],  # (approval_id, status, target, summary)
    queued_deliveries: list[tuple[str, str, str, str]],  # (message_id, status, target, summary)
    triggered_timers: list[tuple[str, str, str, str]],  # (timer_key, status, target, summary)
) -> list[WaitingEntry]:
    """Read-only aggregation of the three pending sources into one filterable list.

    The sources keep their own storage; this view reads them, does not write. The caller provides
    the pre-fetched rows so this function is pure and trivially testable.
    """
    entries: list[WaitingEntry] = []
    for approval_id, status, target, summary in pending_drafts:
        entries.append(WaitingEntry(
            kind=WaitingKind.DRAFT, source_id=approval_id, status=status,
            target=target, summary=summary[:200], created_at="",
        ))
    for message_id, status, target, summary in queued_deliveries:
        entries.append(WaitingEntry(
            kind=WaitingKind.DELIVERY, source_id=message_id, status=status,
            target=target, summary=summary[:200], created_at="",
        ))
    for timer_key, status, target, summary in triggered_timers:
        entries.append(WaitingEntry(
            kind=WaitingKind.TIMER, source_id=timer_key, status=status,
            target=target, summary=summary[:200], created_at="",
        ))
    return entries


def cancel_outbound(
    cancel_fn: Callable[[str], bool],  # returns True when the CAS won (record was still pre-commit)
    source_id: str,
) -> CancelOutcome:
    """Atomic CAS cancel: exactly one of two terminal outcomes, never both or neither.

    ``cancel_fn`` must be an atomic compare-and-set: it returns True only when the record was
    still in a pre-commit phase (PENDING, ATTEMPTING) and was successfully set to CANCELLED.
    It returns False when the record had already entered the irreversible send commit — the
    cancel lost the race. This wrapper is pure: it maps the CAS result to the terminal outcome.
    """
    if cancel_fn(source_id):
        logger.info("[WAITING] Cancel won for %s: cancelled", source_id)
        return CancelOutcome.CANCELLED
    logger.info("[WAITING] Cancel lost race for %s: already sent", source_id)
    return CancelOutcome.ALREADY_SENT_LOST_RACE


def _redact_summary(text: str) -> str:
    if not text:
        return ""
    from myrm_agent_harness.core.security.redact.engine import redact_sensitive_text

    return redact_sensitive_text(text)[:200]


async def cancel_outbound_draft_if_pending(
    approval_id: str,
    *,
    note: str = "Cancelled by owner in Waiting view",
) -> bool:
    """CAS cancel one pending ``outbound_draft`` under SQLite write lock; returns False if lost race."""
    from datetime import datetime, timezone

    from sqlalchemy import select

    from app.database.connection import get_session
    from app.database.factory import acquire_write_lock
    from app.database.models.approval import ApprovalRecord
    from app.services.approvals.outbound_draft import finalize_outbound_draft
    from app.services.approvals.registry import ApprovalRegistry

    async with get_session() as db:
        await acquire_write_lock(db)
        stmt = (
            select(ApprovalRecord)
            .where(ApprovalRecord.id == approval_id)
            .where(ApprovalRecord.action_type == "outbound_draft")
            .where(ApprovalRecord.status == "PENDING")
        )
        record = (await db.execute(stmt)).scalar_one_or_none()
        if record is None:
            return False
        record.status = "REJECTED"
        record.resolved_at = datetime.now(timezone.utc)
        record.reason = f"{record.reason}\n\n[{note}]" if record.reason else note
        await db.commit()
        await db.refresh(record)

    await finalize_outbound_draft(record)
    ApprovalRegistry._publish_resolved(record, action="withdrawn")
    await ApprovalRegistry._sync_copilot_pending(record.chat_id)
    return True


async def collect_waiting_entries() -> list[WaitingEntry]:
    """Read-only aggregation of staged outbound drafts, durable deliveries, and scheduled cron timers."""
    from sqlalchemy import select

    from app.database.connection import get_session
    from app.database.models.approval import ApprovalRecord

    draft_rows: list[tuple[str, str, str, str]] = []
    async with get_session() as db:
        records = (
            (
                await db.execute(
                    select(ApprovalRecord)
                    .where(ApprovalRecord.status == "PENDING")
                    .where(ApprovalRecord.action_type == "outbound_draft")
                    .order_by(ApprovalRecord.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        for rec in records:
            payload = rec.payload or {}
            target = str(payload.get("recipient_id") or payload.get("target") or payload.get("channel") or "")
            content = str(payload.get("draft_content") or payload.get("content") or "")
            draft_rows.append((rec.id, "PENDING_HUMAN_RELEASE", _redact_summary(target), _redact_summary(content)))

    delivery_rows: list[tuple[str, str, str, str]] = []
    try:
        from app.core.channel_bridge import channel_gateway

        if channel_gateway is not None:
            pending_deliveries = await channel_gateway.bus._durable_outbound.list_pending_records()
            for item in pending_deliveries:
                raw_content = item.content.get("content") if isinstance(item.content, dict) else ""
                delivery_rows.append(
                    (
                        item.id,
                        item.phase.upper(),
                        _redact_summary(item.recipient),
                        _redact_summary(str(raw_content or "")),
                    )
                )
    except Exception:
        logger.debug("Durable outbound queue unavailable for waiting view", exc_info=True)

    timer_rows: list[tuple[str, str, str, str]] = []
    try:
        from myrm_agent_harness.toolkits.cron.types import JobStatus

        from app.core.cron.adapters.setup import get_cron_store

        jobs = await get_cron_store().list_jobs()
        for job in jobs:
            if getattr(job, "status", JobStatus.ACTIVE) != JobStatus.ACTIVE:
                continue
            delivery = getattr(job, "delivery", None)
            target = str(getattr(delivery, "target", "") or getattr(delivery, "channel", "") or job.name)
            timer_rows.append((job.id, "PENDING", _redact_summary(target), _redact_summary(job.name)))
    except Exception:
        logger.debug("Cron store unavailable for waiting view", exc_info=True)

    return list_waiting(
        pending_drafts=draft_rows,
        queued_deliveries=delivery_rows,
        triggered_timers=timer_rows,
    )


async def cancel_waiting_item(kind: WaitingKind, source_id: str) -> CancelOutcome:
    """Execute the atomic CAS cancel for a waiting item and map via ``cancel_outbound``."""
    if kind == WaitingKind.DRAFT:
        won = await cancel_outbound_draft_if_pending(source_id)
        return cancel_outbound(lambda _id: won, source_id)
    if kind == WaitingKind.DELIVERY:
        from app.core.channel_bridge import channel_gateway

        if channel_gateway is None:
            return cancel_outbound(lambda _id: False, source_id)
        won = await channel_gateway.bus._durable_outbound.cancel_if_pending(source_id)
        return cancel_outbound(lambda _id: won, source_id)
    raise ValueError("Timer items are read-only in Waiting view; cancel via cron endpoints")
