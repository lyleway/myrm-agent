"""Connector account binding: invalidate pending approvals when the account changes.

[INPUT]
- services.approvals.registry::ApprovalRegistry (POS: the approval store — pending approvals live here)
- toolkits.mcp.config::MCPConfig (POS: connector identity — OAuth issuer, server name, tool includes)

[OUTPUT]
- ConnectorAccountBinding: the identity a pending approval is bound to (issuer + fingerprint + generation)
- bind_approval_to_connector: attach the binding to a pending approval's payload
- invalidate_pending_for_account: void pending approvals when a connector disconnects or changes account
- should_invalidate: whether a binding mismatch means the approval is stale

[POS]
Account changes invalidate the pending approval binding. The binding
is metadata on the approval record, not a new table — approvals already carry a payload dict. The
organization's "allow always blocked" policy stays with the existing switch (`allow_always_writes_blocked`);
this module only handles the pending-approval staleness, not the policy decision.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

_GENERATION_LOCK = threading.Lock()
_CONNECTOR_GENERATIONS: dict[str, int] = {}
_CONNECTOR_FINGERPRINTS: dict[str, str] = {}


@dataclass(frozen=True, slots=True)
class ConnectorAccountBinding:
    """The connector identity a pending approval is bound to.

    issuer: the OAuth issuer URL or server identity (e.g. accounts.google.com, slack's OAuth endpoint)
    account_fingerprint: a stable identifier for the connected account (e.g. hashed email or workspace id)
    generation: a counter incremented when the connection is re-established with a different account
    """

    issuer: str
    account_fingerprint: str
    generation: int = 0


def _parse_generation(raw: object) -> int:
    """Parse stored generation safely; corrupt/non-int payloads degrade fail-safe to 0."""
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    return 0


def reset_connector_generations() -> None:
    """Reset in-memory connector generation counters (for isolated unit tests)."""
    with _GENERATION_LOCK:
        _CONNECTOR_GENERATIONS.clear()
        _CONNECTOR_FINGERPRINTS.clear()


def get_current_binding(issuer: str, *, account_fingerprint: str | None = None) -> ConnectorAccountBinding:
    """Return the current generation & fingerprint binding snapshot for ``issuer``."""
    with _GENERATION_LOCK:
        gen = _CONNECTOR_GENERATIONS.get(issuer, 0)
        fp = account_fingerprint if account_fingerprint is not None else _CONNECTOR_FINGERPRINTS.get(issuer, "")
    return ConnectorAccountBinding(issuer=issuer, account_fingerprint=fp, generation=gen)


def advance_connector_binding(issuer: str, *, account_fingerprint: str = "") -> ConnectorAccountBinding:
    """Advance generation for ``issuer`` upon disconnect, reconnect, or account change."""
    with _GENERATION_LOCK:
        gen = _CONNECTOR_GENERATIONS.get(issuer, 0) + 1
        _CONNECTOR_GENERATIONS[issuer] = gen
        _CONNECTOR_FINGERPRINTS[issuer] = account_fingerprint
    return ConnectorAccountBinding(issuer=issuer, account_fingerprint=account_fingerprint, generation=gen)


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


def bind_approval_to_connector(payload: dict[str, object], binding: ConnectorAccountBinding) -> dict[str, object]:
    """Attach the binding to an approval's payload dict (in-place metadata, no new table)."""
    payload["connector_binding"] = {
        "issuer": binding.issuer,
        "account_fingerprint": binding.account_fingerprint,
        "generation": binding.generation,
    }
    return payload


def bind_connector_payload(payload: dict[str, object], *, action_type: str = "") -> dict[str, object]:
    """Attach current connector binding metadata when ``payload`` targets an MCP/connector issuer."""
    issuer = infer_connector_issuer(payload, action_type=action_type)
    if not issuer:
        return payload
    return bind_approval_to_connector(payload, get_current_binding(issuer))


def should_invalidate(
    stored_binding: dict[str, object] | None,
    current_binding: ConnectorAccountBinding,
) -> bool:
    """Whether a pending approval's binding is stale: the account changed since the approval was created.

    Stale means: the fingerprint differs (different account connected), or the generation advanced
    (the connection was re-established at least once, possibly with the same account — still stale
    because the user might have approved for a different session's connection context).
    """
    if stored_binding is None:
        return False  # unbound approvals are not invalidated by account changes
    stored_issuer = str(stored_binding.get("issuer", ""))
    if stored_issuer and current_binding.issuer and stored_issuer != current_binding.issuer:
        return False
    stored_fingerprint = str(stored_binding.get("account_fingerprint", ""))
    # A non-int generation means a corrupt payload; treating it as 0 keeps the check fail-safe
    # (a current binding with any generation reads as advanced and the approval is invalidated).
    stored_generation = _parse_generation(stored_binding.get("generation", 0))
    if stored_fingerprint != current_binding.account_fingerprint:
        return True  # the account actually changed
    if current_binding.generation > stored_generation:
        return True  # the connection was re-established after the approval was created
    return False


def invalidate_pending_for_account(
    pending_approvals: list[tuple[str, dict[str, object]]],  # (approval_id, payload)
    current_binding: ConnectorAccountBinding,
) -> list[str]:
    """Void pending approvals whose binding is stale for the current connector account.

    Returns the list of invalidated approval ids. The caller (the disconnect/reconnect handler)
    resolves each invalidated approval to DENIED with a clear reason.
    """
    invalidated: list[str] = []
    for approval_id, payload in pending_approvals:
        binding_data = payload.get("connector_binding")
        if isinstance(binding_data, dict) and should_invalidate(binding_data, current_binding):
            invalidated.append(approval_id)
            logger.info(
                "[CONNECTOR_BINDING] Invalidated pending approval %s: account changed (issuer %s, gen %d -> %d)",
                approval_id,
                current_binding.issuer,
                _parse_generation(binding_data.get("generation", 0)),
                current_binding.generation,
            )
    return invalidated


async def invalidate_connector_approvals(
    issuer: str,
    *,
    account_fingerprint: str = "",
    force_all: bool = False,
) -> list[str]:
    """Invalidate matching PENDING approvals in DB when connector disconnects or reconnects."""
    from sqlalchemy import select

    from app.database.connection import get_session
    from app.database.factory import acquire_write_lock
    from app.database.models.approval import ApprovalRecord
    from app.services.agent.backends.mcp_elicitation_handler import resolve_pending_elicitation
    from app.services.approvals.registry import ApprovalRegistry

    current = advance_connector_binding(issuer, account_fingerprint=account_fingerprint)
    reason_note = f"Connector '{issuer}' disconnected or account changed"
    settled_records: list[ApprovalRecord] = []

    async with get_session() as db:
        await acquire_write_lock(db)
        pending_rows = list(
            (await db.execute(select(ApprovalRecord).where(ApprovalRecord.status == "PENDING"))).scalars().all()
        )
        candidates: list[tuple[str, dict[str, object]]] = []
        max_seen_gen = current.generation
        for row in pending_rows:
            payload = dict(row.payload) if isinstance(row.payload, dict) else {}
            binding_data = payload.get("connector_binding")
            if isinstance(binding_data, dict) and str(binding_data.get("issuer", "")) == issuer:
                candidates.append((row.id, payload))
                max_seen_gen = max(max_seen_gen, _parse_generation(binding_data.get("generation", 0)))

        if force_all and max_seen_gen >= current.generation:
            with _GENERATION_LOCK:
                _CONNECTOR_GENERATIONS[issuer] = max_seen_gen + 1
            current = ConnectorAccountBinding(
                issuer=issuer,
                account_fingerprint=account_fingerprint,
                generation=max_seen_gen + 1,
            )

        stale_ids = set(invalidate_pending_for_account(candidates, current))
        if not stale_ids:
            return []

        now = datetime.now(timezone.utc)
        for row in pending_rows:
            if row.id in stale_ids:
                row.status = "REJECTED"
                row.resolved_at = now
                row.reason = f"{row.reason}\n\n[{reason_note}]" if row.reason else reason_note
                settled_records.append(row)
        await db.commit()

    for record in settled_records:
        if record.action_type == "mcp_elicitation":
            resolve_pending_elicitation(record.id, "decline")
        ApprovalRegistry._publish_resolved(record, action="withdrawn")

    for chat_id in {record.chat_id for record in settled_records if record.chat_id}:
        await ApprovalRegistry._sync_copilot_pending(chat_id)

    return [record.id for record in settled_records]