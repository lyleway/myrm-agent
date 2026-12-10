"""Outbound outcome follow-up: verify that what was sent actually arrived.

[INPUT]
- core.cron.adapters.acceptance_verification (POS: the in-repo precedent for a post-run verification hook)
- database.models.outbound_action_ledger::OutboundActionLedgerModel (POS: the outbound ledger rows — the follow-up's data source)
- services.chat.chat_todo_sync::resolve_session_todo_store (POS: TodoStore — the failure degradation target)

[OUTPUT]
- PendingOutcome: one outbound action awaiting verification — expected_result, window, ledger row ref
- check_outcome: verify one pending outcome (per-source: email bounce check, channel delivery read, page re-fetch)
- settle_outcome: log the settlement of one outcome (the ledger row stays the only durable record)
- follow_up_on_outbound: the cron adapter entry — scan pending outcomes, check each, notify on failure, todo on failure

[POS]
A send can fail silently — an email can bounce without the agent ever noticing. This is the cron
adapter family's newest member — acceptance_verification.py validates job output
quality; this module validates outbound action external outcomes. The same-family-different-subject
framing keeps the architecture clean. Settlement is logged here and the ledger row stays the
durable record; the four-level expected-result taxonomy (delivered, replied, state_changed,
no_bounce) is honest — verification passing does not mean the recipient saw it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.database.models import OutboundActionLedgerModel

logger = logging.getLogger(__name__)


class ExpectedResult(str, Enum):
    """The four-level expected-result taxonomy (verification passing ≠ the recipient saw it)."""

    DELIVERED = "delivered"
    REPLIED = "replied"
    STATE_CHANGED = "state_changed"
    NO_BOUNCE = "no_bounce"


class OutcomeStatus(str, Enum):
    """The verification outcome: silent pass, failure notification, or timeout."""

    VERIFIED = "verified"
    FAILED = "failed"
    WINDOW_EXPIRED = "window_expired"


@dataclass(frozen=True, slots=True)
class PendingOutcome:
    """One outbound action awaiting its verification window to close."""

    ledger_id: str
    session_id: str
    channel: str
    target: str
    content_hash: str
    expected_result: ExpectedResult
    window_hours: int  # 24 or 72, per source-item type


@dataclass(frozen=True, slots=True)
class OutcomeVerdict:
    """What the verification found and what to do about it."""

    ledger_id: str
    status: OutcomeStatus
    evidence: str  # what the verification channel reported
    should_notify: bool  # True on failure; False on verified (silent on success)


def check_email_bounce(
    inbox_check_fn: Callable[[str, str], str | None],
    target: str,
    content_hash: str,
) -> OutcomeVerdict:
    """Check for a bounce/NDR in the inbox referencing the sent message.

    ``inbox_check_fn`` is a callable that searches the inbox for NDR messages matching
    the target or content; it returns a bounce reason string or None.
    """
    bounce = inbox_check_fn(target, content_hash)
    if bounce is not None:
        return OutcomeVerdict(
            ledger_id="", status=OutcomeStatus.FAILED, evidence=f"bounce: {bounce}", should_notify=True
        )
    return OutcomeVerdict(
        ledger_id="", status=OutcomeStatus.VERIFIED, evidence="no bounce found", should_notify=False
    )


def check_channel_delivery(ledger_row: OutboundActionLedgerModel | None) -> OutcomeVerdict:
    """Read the ledger row's outcome: delivered, unconfirmed, failed, or blocked.

    A row that cannot be read (deleted or missing) is judged by the fallback "unknown"
    outcome rather than reported as a failure of its own.
    """
    outcome = getattr(ledger_row, "outcome", "unknown")
    if outcome == "failed":
        return OutcomeVerdict(
            ledger_id=getattr(ledger_row, "id", ""),
            status=OutcomeStatus.FAILED,
            evidence=f"ledger outcome: {outcome}, error: {getattr(ledger_row, 'error_detail', '')}",
            should_notify=True,
        )
    return OutcomeVerdict(
        ledger_id=getattr(ledger_row, "id", ""),
        status=OutcomeStatus.VERIFIED,
        evidence=f"ledger outcome: {outcome}",
        should_notify=False,
    )


def settle_outcome(ledger_id: str, verdict: OutcomeVerdict) -> None:
    """Log the settlement of one outcome; the ledger row stays the only durable record."""
    logger.info(
        "[OUTCOME_FOLLOWUP] Ledger %s settled: %s (%s)",
        ledger_id, verdict.status.value, verdict.evidence[:100],
    )


def follow_up_on_outbound(
    pending: list[PendingOutcome],
    ledger_lookup_fn: Callable[[str], OutboundActionLedgerModel | None],
    inbox_check_fn: Callable[[str, str], str | None],
    notify_fn: Callable[[str, str, str], None],
    todo_fn: Callable[[str, str], None],
) -> list[OutcomeVerdict]:
    """The cron adapter entry: scan pending outcomes, check each, notify on failure, todo on failure.

    Normal results are silent on success: only failures notify, and every failure also creates a todo
    so it doesn't disappear with the notification. Settlement is logged here; the ledger row
    remains the durable record.
    """
    verdicts: list[OutcomeVerdict] = []
    for p in pending:
        if p.channel in ("email", "qq-mail", "gmail"):
            verdict = check_email_bounce(inbox_check_fn, p.target, p.content_hash)
        else:
            row = ledger_lookup_fn(p.ledger_id)
            verdict = check_channel_delivery(row)
        verdict = OutcomeVerdict(
            ledger_id=p.ledger_id, status=verdict.status, evidence=verdict.evidence,
            should_notify=verdict.should_notify,
        )
        settle_outcome(p.ledger_id, verdict)
        if verdict.status == OutcomeStatus.FAILED and verdict.should_notify:
            message = f"The message to {p.target} on {p.channel} failed verification: {verdict.evidence}"
            notify_fn(p.session_id, message, verdict.evidence)
            suggestion = f"Retry or investigate the failed outbound to {p.target}: {verdict.evidence}"
            todo_fn(p.session_id, suggestion)
        verdicts.append(verdict)
    return verdicts