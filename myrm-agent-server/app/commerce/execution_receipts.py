"""Execution receipt for a committed spend.

[INPUT]
(No dependencies: plain values in, a frozen dataclass out)

[OUTPUT]
- ExecutionReceipt: a verifiable credential bound to one spending ledger entry — the action digest the spend
  governor computed, tool name, parameter fingerprint, timestamp, external confirmation status
- build_receipt: compose the receipt from the digest and the ledger entry's fields

[POS]
Built by ``CommerceBudgetService.commit_spend`` and returned with the commit result. The digest is the one
the spend governor already computed — no new cryptographic primitives. The success/failure caliber binds
the external confirmation (the entry hash), not an internal assertion.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ExecutionReceipt:
    """One verifiable execution credential bound to a spending ledger entry.

    The receipt's caliber: the external confirmation status code is the source of truth
    for success/failure — not the agent's own assertion that it "did it".
    """

    ledger_id: str
    action_digest: str  # the spend governor's decision context snapshot hash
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
    """Compose one receipt from the digest and the ledger entry's fields."""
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
