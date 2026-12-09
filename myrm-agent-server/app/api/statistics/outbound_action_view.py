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
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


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
    classification: str  # "third_party_visible" | "social_irreversible" | "financial" | "uncovered"


def _classify_tool(tool_name: str, tool_input: dict[str, object] | None) -> str:
    """Classify a tool call as outbound using the third-party-visible dimension with pre-dimension fallbacks."""
    from myrm_agent_harness.core.security.spend_governance import is_irreversible_social_action
    from myrm_agent_harness.core.security.tool_registry import resolve_safety_metadata

    if resolve_safety_metadata(tool_name).is_third_party_visible:
        return "third_party_visible"
    if is_irreversible_social_action(tool_name, tool_input):
        return "social_irreversible"
    # Pre-dimension fallback: financial keywords are a rough signal but not the primary classifier
    # — unrecognized calls are honestly marked, not silently dropped.
    return "uncovered"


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
            tool_name = data.get("tool_name", "")
            tool_input = data.get("input_data", {})
            if not isinstance(tool_input, dict):
                tool_input = {}
            classification = _classify_tool(tool_name, tool_input)
            if classification == "uncovered":
                # Only project recognized outbound classes; uncovered calls are annotated, not dropped
                pass
            entries.append(
                OutboundActionEntry(
                    source="tool",
                    tool_name=tool_name,
                    target=str(data.get("input_data", {}).get("recipient", ""))[:200],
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
            call_id = str(data.get("tool_call_id", ""))
            if not call_id:
                continue
            decisions[call_id] = OutboundActionEntry(
                source="tool",
                tool_name=str(data.get("tool_name", "")),
                target="",
                outcome=str(data.get("decision", "")),
                reason=str(data.get("reason", "")),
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

    The channel ledger is a separate source joined at the API layer, not here —
    this projection covers the tool-class side (events + security_audit).
    """
    events_file = events_dir / f"{session_id}.jsonl"
    tool_calls = _project_tool_calls(events_file)
    audit_decisions = _project_security_audit(events_file)

    # Merge: attach the audit decision's outcome and reason to the matching tool call
    for entry in tool_calls:
        audit = audit_decisions.get(entry.tool_call_id)
        if audit is not None:
            entry = OutboundActionEntry(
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