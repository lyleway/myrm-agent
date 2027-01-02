"""Connector account binding: reject pending approvals when the connector's connection changes.

[INPUT]
- services.approvals.registry::ApprovalRegistry (POS: the approval store — pending approvals live here)
- services.agent.backends.mcp_elicitation_handler::resolve_pending_elicitation (POS: settles the elicitation behind a withdrawn approval)
- database.models.approval::ApprovalRecord (POS: the approval rows; their payload carries the binding marker)

[OUTPUT]
- bind_approval_to_connector: mark an approval payload as bound to a connector issuer
- bind_connector_payload: bind an approval to the issuer its payload targets, when it targets one
- infer_connector_issuer: the connector issuer an approval payload targets ("" when none)
- invalidate_connector_approvals: reject every pending approval bound to an issuer when its connection changes

[POS]
A connection change for an issuer (connect, disconnect, account switch) rejects the pending approvals bound to it,
because each was raised against the connection that just changed. The marker is part of the approval payload, so it is
stored with the approval and survives a restart; this module keeps no state of its own. Whether an account may be
allow-always approved is decided elsewhere; this module only voids pending approvals.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


def _issuer_from_tool_name(tool_name: object) -> str:
    if not isinstance(tool_name, str):
        return ""
    if tool_name.startswith("mcp__"):
        parts = tool_name.split("__", 2)
        if len(parts) >= 2 and parts[1]:
            return parts[1]
    return ""


def infer_connector_issuer(payload: Mapping[str, object], action_type: str = "") -> str:
    """Infer the connector issuer/server name from an approval payload."""
    for key in ("connector_issuer", "server_name", "issuer"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    if issuer := _issuer_from_tool_name(payload.get("tool_name")):
        return issuer
    for list_key in ("actionRequests", "reviewConfigs"):
        items = payload.get(list_key)
        if isinstance(items, list):
            for item in items:
                if isinstance(item, Mapping):
                    for name_key in ("name", "toolName", "tool_name"):
                        if issuer := _issuer_from_tool_name(item.get(name_key)):
                            return issuer
    if action_type == "google_workspace":
        return "google_workspace"
    return ""


def bind_approval_to_connector(payload: dict[str, object], issuer: str) -> dict[str, object]:
    """Mark an approval payload as bound to ``issuer``; a connection change for that issuer rejects it."""
    payload["connector_binding"] = {"issuer": issuer}
    return payload


def bind_connector_payload(payload: dict[str, object], *, action_type: str = "") -> dict[str, object]:
    """Bind an approval to the connector issuer its payload targets, when it targets one."""
    issuer = infer_connector_issuer(payload, action_type=action_type)
    if issuer:
        bind_approval_to_connector(payload, issuer)
    return payload


def _is_bound_to(payload: object, issuer: str) -> bool:
    """Whether an approval payload carries the binding marker for ``issuer``; an empty issuer binds nothing."""
    if not issuer or not isinstance(payload, dict):
        return False
    binding = payload.get("connector_binding")
    return isinstance(binding, dict) and binding.get("issuer") == issuer


async def invalidate_connector_approvals(issuer: str) -> list[str]:
    """Reject every PENDING approval bound to ``issuer``; returns the ids of the rejected approvals.

    Each call rejects all bound approvals still pending, including ones raised after an earlier change. Nothing is
    kept in the process, so a restart cannot make an approval survive the next change.
    """
    from sqlalchemy import select

    from app.database.connection import get_session
    from app.database.factory import acquire_write_lock
    from app.database.models.approval import ApprovalRecord
    from app.services.agent.backends.mcp_elicitation_handler import resolve_pending_elicitation
    from app.services.approvals.registry import ApprovalRegistry

    reason_note = f"Connector '{issuer}' disconnected or account changed"
    async with get_session() as db:
        await acquire_write_lock(db)
        pending = (await db.execute(select(ApprovalRecord).where(ApprovalRecord.status == "PENDING"))).scalars().all()
        stale = [row for row in pending if _is_bound_to(row.payload, issuer)]
        if not stale:
            return []
        now = datetime.now(timezone.utc)
        for row in stale:
            row.status = "REJECTED"
            row.resolved_at = now
            row.reason = f"{row.reason}\n\n[{reason_note}]" if row.reason else reason_note
        await db.commit()

    logger.info("[CONNECTOR_BINDING] Rejected %d pending approval(s) bound to '%s'", len(stale), issuer)
    for record in stale:
        if record.action_type == "mcp_elicitation":
            resolve_pending_elicitation(record.id, "decline")
        ApprovalRegistry._publish_resolved(record, action="withdrawn")
    for chat_id in {record.chat_id for record in stale if record.chat_id}:
        await ApprovalRegistry._sync_copilot_pending(chat_id)
    return [record.id for record in stale]
