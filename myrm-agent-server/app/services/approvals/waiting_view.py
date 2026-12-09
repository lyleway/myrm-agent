"""Unified Waiting view and atomic CAS cancel for queued outbound messages (R14).

[INPUT]
- services.approvals.registry::ApprovalRegistry.find_pending_outbound_drafts (POS: the draft staging queue from R13)
- channels.reliability.durable_outbound::DurableOutboundGate (POS: the durable delivery queue)
- app.database.models.approval::ApprovalRecord (POS: staged outbound_draft records)

[OUTPUT]
- WaitingEntry: one row in the unified view — kind (draft|delivery|timer), source_id, status, target, summary
- list_waiting: read-only aggregation of the three pending sources; does not change any storage
- cancel_outbound: atomic CAS cancel — only when the record has not entered the irreversible send commit
  phase; returns exactly one of (cancelled, already_sent_lost_race), never both or neither

[POS]
waku-agent's unified Waiting view and CAS cancel is the direct precedent (E15). The three sources
keep their own storage; this module only reads them for the view and arbitrates the cancel-vs-send
race atomically. The cancel targets only the delivery queue and staged drafts — timers are read-only
in this view (their cancellation goes through the timer scheduler, not here).
"""

from __future__ import annotations

import logging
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
    cancel_fn,  # Callable[[str], bool] — returns True when the CAS won (record was still pre-commit)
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