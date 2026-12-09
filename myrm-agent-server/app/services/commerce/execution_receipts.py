"""Execution receipts and circuit breaker for high-stakes outbound actions (R12).

[INPUT]
- core.security.spend_governance::compute_action_digest (POS: the existing credential function — reused, not replaced)
- database.models.outbound_action_ledger::OutboundActionLedgerModel (POS: the R10 ledger rows receipts attach to)

[OUTPUT]
- ExecutionReceipt: a cryptographic credential bound to one ledger row — decision context hash, tool ID,
  parameter fingerprint, timestamp, external confirmation status
- build_receipt: compose the receipt from the action's digest and the ledger row's fields
- CircuitBreakerState: the breaker's three states and transition helpers
- check_circuit_breaker: detect slippage anomalies or drawdown exceeding the hard cap

[POS]
R12 reuses compute_action_digest (E12: the function exists for financial approval cards) — no new
cryptographic primitives. The receipt's success/failure caliber binds the external confirmation
status code, not an internal assertion. The circuit breaker's implementation order is pinned after
R10 and R11 (data first, enforcement later — the spec's 表三 dependency).
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from enum import Enum

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ExecutionReceipt:
    """One verifiable execution credential bound to a ledger row (R12).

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


class CircuitBreakerState(str, Enum):
    """The circuit breaker's three states for the outbound permission."""

    ACTIVE = "active"  # normal operation
    PAUSED_CIRCUIT_BROKEN = "paused_circuit_broken"  # anomaly detected, outbound blocked
    RECOVERED = "recovered"  # manual or threshold-based recovery


def check_circuit_breaker(
    *,
    slippage_values: list[float],  # recent slippage readings for the session
    net_pnl: float,  # current session P&L
    drawdown_hard_cap: float,  # e.g. 0.03 for 3% maximum drawdown
    slippage_anomaly_threshold: float = 0.05,  # 5 standard deviations or absolute cap
) -> CircuitBreakerState:
    """Detect whether the circuit breaker should trip.

    Evidence: @eco_king's extreme-market protection demand (source item R12).
    The breaker trips when: (a) consecutive slippage exceeds the anomaly threshold, or
    (b) net P&L drawdown exceeds the hard cap. Both must be calibrated from real data
    before enforcement; the defaults are conservative starting points.
    """
    # Slippage anomaly: any single reading above the threshold
    for slippage in slippage_values:
        if abs(slippage) > slippage_anomaly_threshold:
            logger.warning("[CIRCUIT_BREAKER] Slippage anomaly: %.4f > %.4f", slippage, slippage_anomaly_threshold)
            return CircuitBreakerState.PAUSED_CIRCUIT_BROKEN

    # Drawdown hard cap: net P&L below the negative cap
    if net_pnl < -abs(drawdown_hard_cap):
        logger.warning("[CIRCUIT_BREAKER] Drawdown: %.4f < -%.4f", net_pnl, drawdown_hard_cap)
        return CircuitBreakerState.PAUSED_CIRCUIT_BROKEN

    return CircuitBreakerState.ACTIVE