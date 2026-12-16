"""Execution receipts for high-stakes outbound actions.

[INPUT]
- core.security.spend_governance::compute_action_digest (POS: the existing credential function — reused, not replaced)
- database.models.outbound_action_ledger::OutboundActionLedgerModel (POS: the outbound ledger rows receipts attach to)

[OUTPUT]
- ExecutionReceipt: a cryptographic credential bound to one ledger row — decision context hash, tool ID,
  parameter fingerprint, timestamp, external confirmation status
- build_receipt: compose the receipt from the action's digest and the ledger row's fields

[POS]
Receipts reuse compute_action_digest (the existing financial approval digest function) — no new
cryptographic primitives. The receipt's success/failure caliber binds the external confirmation
status code, not an internal assertion.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ExecutionReceipt:
    """One verifiable execution credential bound to a ledger row.

    The receipt's caliber: the external confirmation status code is the source of truth
    for success/failure — not the agent's own assertion that it "did it".
    """

    ledger_id: str
    action_digest: str  # from compute_action_digest — the decision context snapshot hash
    tool_name: str
    parameter_fingerprint: str  # sha256 of the normalized parameters
    timestamp: str  # ISO timestamp of execution
    external_confirmation: str  # the target system's status code or transaction hash
    net_pnl: float | None = None  # net profit/loss for financial actions (None for non-financial)
    slippage: float | None = None  # slippage deviation for trading actions


def _parameter_fingerprint(params: dict[str, object]) -> str:
    """Deterministic sha256 of the normalized parameters."""
    normalized = json.dumps(params, sort_keys=True, default=str)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def build_receipt(
    *,
    ledger_id: str,
    action_digest: str,
    tool_name: str,
    params: dict[str, object],
    timestamp: str,
    external_confirmation: str,
    net_pnl: float | None = None,
    slippage: float | None = None,
) -> ExecutionReceipt:
    """Compose one receipt from the digest and the ledger row's fields."""
    return ExecutionReceipt(
        ledger_id=ledger_id,
        action_digest=action_digest,
        tool_name=tool_name,
        parameter_fingerprint=_parameter_fingerprint(params),
        timestamp=timestamp,
        external_confirmation=external_confirmation,
        net_pnl=net_pnl,
        slippage=slippage,
    )
