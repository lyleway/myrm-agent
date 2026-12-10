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
from dataclasses import dataclass

logger = logging.getLogger(__name__)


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


def bind_approval_to_connector(payload: dict[str, object], binding: ConnectorAccountBinding) -> dict[str, object]:
    """Attach the binding to an approval's payload dict (in-place metadata, no new table)."""
    payload["connector_binding"] = {
        "issuer": binding.issuer,
        "account_fingerprint": binding.account_fingerprint,
        "generation": binding.generation,
    }
    return payload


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
    stored_fingerprint = str(stored_binding.get("account_fingerprint", ""))
    # A non-int generation means a corrupt payload; treating it as 0 keeps the check fail-safe
    # (a current binding with any generation reads as advanced and the approval is invalidated).
    stored_generation_raw = stored_binding.get("generation", 0)
    stored_generation = stored_generation_raw if isinstance(stored_generation_raw, int) else 0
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
                approval_id, current_binding.issuer,
                int(binding_data.get("generation", 0)), current_binding.generation,
            )
    return invalidated