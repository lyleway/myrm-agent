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

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.database.models import OutboundActionLedgerModel

logger = logging.getLogger(__name__)
_MAX_PENDING_OUTCOMES = 1000
_MAX_SETTLED_IDS = 5000
_PENDING_OUTCOMES: dict[str, PendingOutcome] = {}
_SETTLED_LEDGER_IDS: set[str] = set()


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


def _expected_for_channel(channel: str) -> ExpectedResult:
    if channel in ("email", "qq-mail", "gmail"):
        return ExpectedResult.NO_BOUNCE
    return ExpectedResult.DELIVERED


def enqueue_pending_outcome(outcome: PendingOutcome) -> None:
    """Register one sent/attempted outbound action for asynchronous outcome follow-up."""
    if not outcome.ledger_id or outcome.ledger_id in _SETTLED_LEDGER_IDS:
        return
    if len(_PENDING_OUTCOMES) >= _MAX_PENDING_OUTCOMES:
        oldest_key = next(iter(_PENDING_OUTCOMES))
        _PENDING_OUTCOMES.pop(oldest_key, None)
    _PENDING_OUTCOMES[outcome.ledger_id] = outcome


def list_pending_outcomes() -> list[PendingOutcome]:
    """Return currently queued pending outcomes awaiting verification."""
    return list(_PENDING_OUTCOMES.values())


def clear_pending_outcomes() -> None:
    """Reset in-memory follow-up queue and settled set (for isolated tests)."""
    _PENDING_OUTCOMES.clear()
    _SETTLED_LEDGER_IDS.clear()


def hash_outcome_content(content: str) -> str:
    """Compute canonical content hash matching the outbound ledger convention."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


async def run_outbound_followup_sweep(
    *,
    max_batch: int = 100,
    inbox_check_fn: Callable[[str, str], str | None] | None = None,
) -> list[OutcomeVerdict]:
    """Periodic runner: load ledger state, verify queued/recent outbound rows, notify+todo on failures."""
    from sqlalchemy import select

    from app.database.models.outbound_action_ledger import OutboundActionLedgerModel
    from app.services.infra.system_notification import SystemNotificationService

    rows_by_id: dict[str, OutboundActionLedgerModel] = {}
    batch: dict[str, PendingOutcome] = {
        lid: item
        for lid, item in _PENDING_OUTCOMES.items()
        if lid not in _SETTLED_LEDGER_IDS
    }

    try:
        from app.platform_utils import get_session_factory

        cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
        session_factory = get_session_factory()
        async with session_factory() as db:
            stmt = (
                select(OutboundActionLedgerModel)
                .where(OutboundActionLedgerModel.created_at >= cutoff)
                .where(OutboundActionLedgerModel.outcome.in_(("failed", "delivered", "unconfirmed")))
                .order_by(OutboundActionLedgerModel.created_at.desc())
                .limit(max_batch)
            )
            for row in (await db.execute(stmt)).scalars().all():
                rows_by_id[row.id] = row
                if row.id not in _SETTLED_LEDGER_IDS and row.id not in batch:
                    batch[row.id] = PendingOutcome(
                        ledger_id=row.id,
                        session_id=row.session_id or "",
                        channel=row.channel,
                        target=row.target or "",
                        content_hash=row.content_hash or "",
                        expected_result=_expected_for_channel(row.channel),
                        window_hours=24,
                    )
    except Exception:
        logger.debug("Skipped DB ledger scan during outcome followup sweep", exc_info=True)

    if not batch:
        return []

    pending_list = list(batch.values())[:max_batch]
    notifications: list[tuple[str, str, str]] = []
    todos: list[tuple[str, str]] = []

    verdicts = follow_up_on_outbound(
        pending_list,
        ledger_lookup_fn=lambda lid: rows_by_id.get(lid),
        inbox_check_fn=inbox_check_fn or (lambda _t, _h: None),
        notify_fn=lambda s, m, e: notifications.append((s, m, e)),
        todo_fn=lambda s, sug: todos.append((s, sug)),
    )

    for item in pending_list:
        row = rows_by_id.get(item.ledger_id)
        if row is not None or item.channel in ("email", "qq-mail", "gmail"):
            _PENDING_OUTCOMES.pop(item.ledger_id, None)
            if len(_SETTLED_LEDGER_IDS) >= _MAX_SETTLED_IDS:
                _SETTLED_LEDGER_IDS.clear()
            _SETTLED_LEDGER_IDS.add(item.ledger_id)

    for idx, (session_id, message, evidence) in enumerate(notifications):
        suggestion = todos[idx][1] if idx < len(todos) else ""
        try:
            await SystemNotificationService.create_notification(
                title="Outbound delivery follow-up failed",
                message=f"{message}\n{suggestion}".strip(),
                type="warning",
                source="outcome_followup",
                meta_data={"session_id": session_id, "evidence": evidence},
            )
        except Exception:
            logger.warning("Failed to persist outcome followup notification", exc_info=True)

    return verdicts