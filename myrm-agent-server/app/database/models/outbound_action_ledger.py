"""Append-only outbound action ledger: what left this system, to whom, with what outcome.

[INPUT]
- channels.core.outbound_dispatch::OutboundDispatchMixin._deliver (POS: the unified settle step both exits write from)
- channels.core.outbound_prepare::apply_outbound_risk_gate (POS: the pre-send gate that writes the blocked outcome)

[OUTPUT]
- OutboundActionLedgerModel: one row per outbound attempt — target, channel, session link, outcome (delivered,
  unconfirmed, failed, blocked) and the error detail (exception class for a failure, rule names for a block); no message text
- record_outbound_action: fire-and-forget append; delivery must never wait on the audit write
- schedule_outbound_ledger_write: the non-blocking entry both callers use; skipped when no event loop runs

[POS]
The queue is a todo, not a history: durable outbound acks delete entries on delivery. The
unified settle step's module contract says "a failure is always recorded exactly once" — this
table writes a ledger row at both the success and failure exits, the only place all outbound paths
share. The table holds no message text in any outcome: a summary or a hash of a message would keep what it says
(a phone number is found from its hash by trying numbers), and an exception's text can quote the message back.
Reply full text stays in channel_messages.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, Index, String, Text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.database.models.base import Base

logger = logging.getLogger(__name__)
_LEDGER_BACKGROUND_TASKS: set[asyncio.Task[object]] = set()


class OutboundActionLedgerModel(Base):
    """One outbound action: what left, to whom, how it ended. Append-only."""

    __tablename__ = "outbound_action_ledger"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    channel: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    target: Mapped[str | None] = mapped_column(Text, nullable=True)
    session_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    trace_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    agent_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False, index=True
    )

    __table_args__ = (Index("ix_outbound_action_ledger_channel_outcome", "channel", "outcome"),)


def _redact_ledger_text(text: str) -> str:
    if not text:
        return ""
    from myrm_agent_harness.api import redact_sensitive_text

    return redact_sensitive_text(text)


def record_outbound_action(
    db: AsyncSession | object,
    *,
    channel: str,
    target: str,
    session_id: str,
    trace_id: str,
    agent_id: str,
    outcome: str,
    error_detail: str | None = None,
) -> str | None:
    """Append one ledger row; fire-and-forget — delivery must not wait on the audit write."""
    try:
        safe_target = _redact_ledger_text(target)[:500] if target else None
        safe_error = _redact_ledger_text(error_detail)[:1000] if error_detail else None
        row_id = str(uuid.uuid4())
        row = OutboundActionLedgerModel(
            id=row_id,
            channel=channel,
            target=safe_target,
            session_id=session_id or None,
            trace_id=trace_id or None,
            agent_id=agent_id or None,
            outcome=outcome,
            error_detail=safe_error,
        )
        add_fn = getattr(db, "add", None)
        if not callable(add_fn):
            return None
        add_fn(row)
        return row_id
    except Exception:
        logger.warning("Failed to append outbound action ledger row", exc_info=True)
        return None


async def persist_outbound_action_async(
    *,
    channel: str,
    target: str,
    session_id: str,
    trace_id: str,
    agent_id: str,
    outcome: str,
    error_detail: str | None = None,
) -> None:
    """Persist one redacted outbound action ledger row via its own short-lived DB session."""
    try:
        from app.platform_utils import get_session_factory

        session_factory = get_session_factory()
        async with session_factory() as db:
            row_id = record_outbound_action(
                db,
                channel=channel,
                target=target,
                session_id=session_id,
                trace_id=trace_id,
                agent_id=agent_id,
                outcome=outcome,
                error_detail=error_detail,
            )
            if row_id is not None:
                await db.commit()
    except Exception:
        # Delivery must not wait on the audit write, but a lost row leaves an outbound action without a record,
        # so the failure has to reach production logs (DEBUG is off there).
        logger.warning("Failed to persist outbound ledger row (channel=%s outcome=%s)", channel, outcome, exc_info=True)


def schedule_outbound_ledger_write(
    *,
    channel: str,
    target: str,
    session_id: str,
    trace_id: str,
    agent_id: str,
    outcome: str,
    error_detail: str | None = None,
) -> None:
    """Schedule a non-blocking ledger write on the running loop.

    Delivery must neither wait on nor fail because of the audit write, so without a running loop
    the row is skipped rather than written inline.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(
        persist_outbound_action_async(
            channel=channel,
            target=target,
            session_id=session_id,
            trace_id=trace_id,
            agent_id=agent_id,
            outcome=outcome,
            error_detail=error_detail,
        )
    )
    _LEDGER_BACKGROUND_TASKS.add(task)
    task.add_done_callback(_LEDGER_BACKGROUND_TASKS.discard)
