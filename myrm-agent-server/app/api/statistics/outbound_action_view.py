"""Outbound action projection: identify third-party-visible tool calls from the event stream and
security_audit events, merge them with the channel ledger, and expose one filterable view.

[INPUT]
- core.security.tool_registry::resolve_safety_metadata (POS: the third-party-visible safety dimension)
- core.security.spend_governance::is_irreversible_social_action, is_financial_or_spend_tool (POS: the
  pre-dimension fallback classifiers)
- database.models.outbound_action_ledger::OutboundActionLedgerModel (POS: the channel-side outbound ledger)

[OUTPUT]
- OutboundActionEntry: one outbound action from either source (tool-class or channel), with target,
  outcome, source, and the reason when blocked
- project_outbound_actions: read-side projection over event stream JSONL + security_audit + channel ledger;
  no new writes — the tool-class side reads the existing per-session event log, the channel side reads the ledger

[POS]
The event stream (per-session JSONL) holds tool call facts; the security_audit events hold approval
decisions; the channel ledger holds channel-class delivery outcomes. This module projects all
three into one list, filtering by the third-party-visible dimension. Before the dimension covers every
registered tool, the projection falls back to the existing irreversible-social and financial classifiers
and marks unrecognized calls as classification_uncovered — an honest boundary, not a silent gap.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.config.settings import settings
from app.core.utils.errors import internal_error
from app.core.utils.response_utils import success_response
from app.database.connection import get_db
from app.schemas.responses import StandardSuccessResponse

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)
router = APIRouter()

_TARGET_INPUT_KEYS = (
    "recipient",
    "destination",
    "to",
    "target",
    "recipient_id",
    "chat_id",
    "channel",
    "url",
    "command",
)


def _redact_view_text(text: str) -> str:
    if not text:
        return ""
    from myrm_agent_harness.core.security.redact.engine import redact_sensitive_text

    return redact_sensitive_text(text)


@dataclass(frozen=True, slots=True)
class OutboundActionEntry:
    """One outbound action visible to the user: who, what, to whom, how it ended."""

    source: str  # "tool" | "channel"
    tool_name: str  # tool name for tool-class, channel name for channel-class
    target: str  # recipient or channel identity
    outcome: str  # delivered, unconfirmed, failed, blocked, approved, denied, pending
    reason: str  # why blocked or approved (the security_audit reason)
    timestamp: str  # ISO timestamp
    session_id: str
    tool_call_id: str  # links to the audit decision
    agent_id: str
    classification: str  # "third_party_visible" | "social_irreversible" | "financial" | "uncovered" | "channel"


def _classify_tool(tool_name: str, tool_input: dict[str, object] | None) -> str:
    """Classify a tool call as outbound using the third-party-visible dimension with pre-dimension fallbacks."""
    from myrm_agent_harness.core.security.spend_governance import (
        is_financial_or_spend_tool,
        is_irreversible_social_action,
    )
    from myrm_agent_harness.core.security.tool_registry import resolve_safety_metadata

    if resolve_safety_metadata(tool_name).is_third_party_visible:
        return "third_party_visible"
    if is_irreversible_social_action(tool_name, tool_input):
        return "social_irreversible"
    if is_financial_or_spend_tool(tool_name, tool_input):
        return "financial"
    return "uncovered"


def _extract_target(tool_input: dict[str, object]) -> str:
    for key in _TARGET_INPUT_KEYS:
        val = tool_input.get(key)
        if isinstance(val, str) and val.strip():
            return _redact_view_text(val.strip())[:200]
    return ""


def _project_tool_calls(events_file: Path) -> list[OutboundActionEntry]:
    """Read one session's event-stream JSONL and project outbound tool calls."""
    entries: list[OutboundActionEntry] = []
    if not events_file.is_file():
        return entries
    try:
        for line in events_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("event_type") != "tool_call":
                continue
            data = event.get("data", {})
            if not isinstance(data, dict):
                continue
            tool_name = str(data.get("tool_name", ""))
            tool_input = data.get("input_data", {})
            if not isinstance(tool_input, dict):
                tool_input = {}
            classification = _classify_tool(tool_name, tool_input)
            entries.append(
                OutboundActionEntry(
                    source="tool",
                    tool_name=tool_name,
                    target=_extract_target(tool_input),
                    outcome="approved" if data.get("success") else "failed",
                    reason="",
                    timestamp=str(data.get("timestamp", "")),
                    session_id=str(event.get("session_id", "")),
                    tool_call_id=str(data.get("tool_call_id", "")),
                    agent_id=str(event.get("agent_id", "")),
                    classification=classification,
                )
            )
    except Exception:
        logger.warning("Failed to project outbound actions from %s", events_file, exc_info=True)
    return entries


def _project_security_audit(events_file: Path) -> dict[str, OutboundActionEntry]:
    """Read one session's security_audit events and key them by tool_call_id for the view."""
    decisions: dict[str, OutboundActionEntry] = {}
    if not events_file.is_file():
        return decisions
    try:
        for line in events_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("event_type") != "security_audit":
                continue
            data = event.get("data", {})
            if not isinstance(data, dict):
                continue
            call_id = str(data.get("tool_call_id", ""))
            if not call_id:
                continue
            decisions[call_id] = OutboundActionEntry(
                source="tool",
                tool_name=str(data.get("tool_name", "")),
                target="",
                outcome=str(data.get("decision", "")),
                reason=_redact_view_text(str(data.get("reason", "")))[:300],
                timestamp=str(data.get("timestamp", "")),
                session_id=str(event.get("session_id", "")),
                tool_call_id=call_id,
                agent_id="",
                classification="",
            )
    except Exception:
        logger.warning("Failed to project security audit from %s", events_file, exc_info=True)
    return decisions


def project_outbound_actions(events_dir: Path, session_id: str) -> list[OutboundActionEntry]:
    """Project all outbound actions for one session: tool calls + audit decisions, merged by tool_call_id.

    The channel ledger is joined at the API layer (`list_outbound_action_view`);
    this projection covers the tool-class side (events + security_audit).
    """
    events_file = events_dir / f"{session_id}.jsonl"
    tool_calls = _project_tool_calls(events_file)
    audit_decisions = _project_security_audit(events_file)

    # Merge: write updated entry back into tool_calls with matched security_audit outcome and reason
    for idx, entry in enumerate(tool_calls):
        audit = audit_decisions.get(entry.tool_call_id)
        if audit is not None:
            tool_calls[idx] = OutboundActionEntry(
                source=entry.source,
                tool_name=entry.tool_name,
                target=entry.target,
                outcome=audit.outcome if audit.outcome else entry.outcome,
                reason=audit.reason,
                timestamp=entry.timestamp,
                session_id=entry.session_id,
                tool_call_id=entry.tool_call_id,
                agent_id=entry.agent_id,
                classification=entry.classification,
            )
    return tool_calls


async def list_outbound_action_view(
    db: AsyncSession,
    *,
    events_dir: Path | None = None,
    session_id: str | None = None,
    outcome: str | None = None,
    source: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[OutboundActionEntry], int]:
    """Aggregate redacted channel ledger rows and event-log tool projections for REST viewing."""
    from app.database.models.outbound_action_ledger import OutboundActionLedgerModel

    entries: list[OutboundActionEntry] = []

    if source in (None, "channel"):
        stmt = select(OutboundActionLedgerModel).order_by(OutboundActionLedgerModel.created_at.desc())
        if session_id:
            stmt = stmt.where(OutboundActionLedgerModel.session_id == session_id)
        if outcome:
            stmt = stmt.where(OutboundActionLedgerModel.outcome == outcome)
        rows = (await db.execute(stmt.limit(max(limit + offset, 200)))).scalars().all()
        for row in rows:
            entries.append(
                OutboundActionEntry(
                    source="channel",
                    tool_name=row.channel,
                    target=_redact_view_text(row.target or ""),
                    outcome=row.outcome,
                    reason=_redact_view_text(row.error_detail or row.content_summary or "")[:300],
                    timestamp=row.created_at.isoformat() if row.created_at else "",
                    session_id=row.session_id or "",
                    tool_call_id="",
                    agent_id=row.agent_id or "",
                    classification="channel",
                )
            )

    if source in (None, "tool"):
        resolved_dir = events_dir if events_dir is not None else Path(settings.database.event_log_dir)
        if resolved_dir.is_dir():
            if session_id:
                tool_entries = project_outbound_actions(resolved_dir, session_id)
            else:
                jsonl_files = sorted(resolved_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:25]
                tool_entries = []
                for path in jsonl_files:
                    tool_entries.extend(project_outbound_actions(resolved_dir, path.stem))
            for item in tool_entries:
                if outcome and item.outcome.lower() != outcome.lower():
                    continue
                entries.append(item)

    entries.sort(key=lambda item: item.timestamp, reverse=True)
    total = len(entries)
    return entries[offset : offset + limit], total


@router.get("/outbound-actions", response_model=StandardSuccessResponse)
async def get_outbound_actions(
    session_id: str | None = Query(None, description="Optional session identifier filter"),
    outcome: str | None = Query(None, description="Optional outcome filter"),
    source: str | None = Query(None, pattern=r"^(tool|channel)$", description="Optional source filter"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """List redacted outbound actions merged from channel ledger and tool event streams."""
    try:
        items, total = await list_outbound_action_view(
            db,
            session_id=session_id,
            outcome=outcome,
            source=source,
            limit=limit,
            offset=offset,
        )
        return success_response(
            data={
                "items": [asdict(item) for item in items],
                "total": total,
                "limit": limit,
                "offset": offset,
            }
        )
    except Exception as exc:
        raise internal_error(operation="List outbound actions", exception=exc) from exc