"""Append-only outbound action ledger: what left this system, to whom, with what outcome (R10).

[INPUT]
- channels.core.outbound_dispatch::OutboundBus._deliver (POS: the unified settle step both exits write from)

[OUTPUT]
- OutboundActionLedgerModel: one row per outbound attempt — target, redacted summary+hash, channel,
  session link, outcome (delivered, unconfirmed, failed, blocked)
- record_outbound_action: fire-and-forget append; delivery must never wait on the audit write

[POS]
The queue is a todo, not a history: durable outbound acks delete entries on delivery (E13). The
unified settle step's module contract says "a failure is always recorded exactly once" (E11) — this
table writes a ledger row at both the success and failure exits, the only place all outbound paths
share. Reply full text stays in channel_messages; this table stores target, hash, and outcome only.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime

from sqlalchemy import DateTime, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.models.base import Base

logger = logging.getLogger(__name__)


class OutboundActionLedgerModel(Base):
    """One outbound action: what left, to whom, how it ended. Append-only."""

    __tablename__ = "outbound_action_ledger"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    channel: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    target: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    content_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    session_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    trace_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    agent_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False, index=True
    )

    __table_args__ = (
        Index("ix_outbound_action_ledger_channel_outcome", "channel", "outcome"),
    )


def _hash_redacted_content(redacted_content: str) -> str:
    return hashlib.sha256(redacted_content.encode("utf-8")).hexdigest()


def record_outbound_action(
    db,
    *,
    channel: str,
    target: str,
    redacted_content: str,
    session_id: str,
    trace_id: str,
    agent_id: str,
    outcome: str,
    error_detail: str | None = None,
) -> None:
    """Append one ledger row; fire-and-forget — delivery must not wait on the audit write."""
    import uuid

    try:
        row = OutboundActionLedgerModel(
            id=str(uuid.uuid4()),
            channel=channel,
            target=target[:500] if target else None,
            content_hash=_hash_redacted_content(redacted_content) if redacted_content else None,
            content_summary=redacted_content[:200] if redacted_content else None,
            session_id=session_id or None,
            trace_id=trace_id or None,
            agent_id=agent_id or None,
            outcome=outcome,
            error_detail=error_detail,
        )
        db.add(row)
    except Exception:
        logger.warning("Failed to append outbound action ledger row", exc_info=True)