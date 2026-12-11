"""Commerce Budget Service for the spending limit gate.

[INPUT]
- myrm_agent_harness.core.security.spend.spend_governor::SpendGovernor, SpendGovernorConfig
- app.commerce.spending_ledger::SpendingLedgerEntry, SpendingLedgerStore, get_spending_ledger_store
- pydantic::BaseModel, Field

[OUTPUT]
- CommerceBudgetConfigDTO: 预算设置 DTO
- CommerceBudgetStatusDTO: 预算状态与指标 DTO
- CommerceBudgetService: 业务服务
- get_commerce_budget_service: 单例访问器

[POS]
Server-level commerce budget orchestrator coordinating SpendGovernor and persistent SpendingLedger.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import asdict
from datetime import datetime, timezone

from myrm_agent_harness.api.security import (
    SpendGovernor,
    SpendGovernorConfig,
)
from pydantic import BaseModel, Field

from app.commerce.spending_ledger import (
    SpendingLedgerEntry,
    SpendingLedgerStore,
    get_spending_ledger_store,
)
from app.services.commerce.execution_receipts import (
    ExecutionReceipt,
    build_receipt,
    check_circuit_breaker,
)

logger = logging.getLogger(__name__)


class CommerceBudgetConfigDTO(BaseModel):
    """Configuration payload for commerce spending limits."""

    daily_cap_cents: int = Field(default=1000, ge=10, le=100000, description="Daily limit in USD Cents")
    per_action_cap_cents: int = Field(default=200, ge=10, le=5000, description="Per-action limit in USD Cents")
    allowed_merchants: list[str] = Field(
        default_factory=lambda: [
            "*.openai.com",
            "api.anthropic.com",
            "namesilo.com",
            "namecheap.com",
            "2captcha.com",
            "capsolver.com",
            "stripe.com",
        ],
        description="Allowed merchant domain patterns",
    )
    currency: str = Field(default="USD", description="Currency ISO code")
    is_frozen: bool = Field(default=False, description="Emergency circuit breaker state")
    lease_ttl_seconds: int = Field(default=120, ge=10, le=600, description="Reservation lease TTL")


class CommerceBudgetStatusDTO(BaseModel):
    """Live status and real-time metrics for the commerce spending budget."""

    daily_cap_cents: int
    per_action_cap_cents: int
    daily_spent_cents: int
    active_reserved_cents: int
    remaining_cents: int
    currency: str
    is_frozen: bool
    allowed_merchants: list[str]
    total_leases_tracked: int


class PreAuthResultDTO(BaseModel):
    """Result of requesting a pre-authorized spend voucher."""

    success: bool
    code: str
    message: str
    lease_id: str | None = None
    voucher: str | None = None
    amount_cents: int = 0
    merchant_domain: str = ""
    expires_at: float | None = None


class VirtualCardVoucherDTO(BaseModel):
    """In-memory one-time voucher record bound to a merchant domain and amount cap (no card is issued)."""

    voucher_id: str
    merchant_domain: str
    amount_cap_cents: int
    currency: str = "USD"
    session_id: str = ""
    expires_at: float
    status: str = "active"


class CommerceBudgetService:
    """Orchestrates in-memory SpendGovernor state machine with persistent SpendingLedger."""

    def __init__(
        self,
        governor: SpendGovernor | None = None,
        ledger_store: SpendingLedgerStore | None = None,
    ) -> None:
        self._governor = governor or SpendGovernor()
        self._ledger = ledger_store or get_spending_ledger_store()
        self._lock = threading.RLock()
        self._vouchers: dict[str, VirtualCardVoucherDTO] = {}
        self._reconcile_daily_spent()

    def _reconcile_daily_spent(self) -> None:
        """Restore today's committed spend baseline into in-memory SpendGovernor."""
        with self._lock:
            now = time.time()
            today_utc_start = (int(now) // 86400) * 86400
            today_spent = self._ledger.get_committed_cents_since(float(today_utc_start))
            if hasattr(self._governor, "restore_daily_spent"):
                self._governor.restore_daily_spent(today_spent, now=now)

    def get_status(self) -> CommerceBudgetStatusDTO:
        """Fetch current budget caps and real-time spend metrics."""
        with self._lock:
            metrics = self._governor.get_metrics()
            return CommerceBudgetStatusDTO(
                daily_cap_cents=metrics["dailyCapCents"],
                per_action_cap_cents=metrics["perActionCapCents"],
                daily_spent_cents=metrics["dailySpentCents"],
                active_reserved_cents=metrics["activeReservedCents"],
                remaining_cents=metrics["remainingCents"],
                currency=metrics["currency"],
                is_frozen=metrics["isFrozen"],
                allowed_merchants=metrics["allowedMerchants"],
                total_leases_tracked=metrics["totalLeasesTracked"],
            )

    def update_config(self, config: CommerceBudgetConfigDTO) -> CommerceBudgetStatusDTO:
        """Update spending limits and merchant domain whitelist."""
        with self._lock:
            new_governor_config = SpendGovernorConfig(
                daily_cap_cents=config.daily_cap_cents,
                per_action_cap_cents=config.per_action_cap_cents,
                allowed_merchants=tuple(config.allowed_merchants),
                currency=config.currency,
                is_frozen=config.is_frozen,
                lease_ttl_seconds=config.lease_ttl_seconds,
            )
            self._governor.update_config(new_governor_config)
            return self.get_status()

    def set_freeze(self, freeze: bool) -> CommerceBudgetStatusDTO:
        """Trigger or release emergency freeze circuit breaker."""
        with self._lock:
            if freeze:
                self._governor.freeze()
            else:
                self._governor.unfreeze()
            return self.get_status()

    def pre_authorize_spend(
        self,
        merchant_domain: str,
        amount_cents: int,
        session_id: str = "global",
        task_id: str | None = None,
        idempotency_key: str = "",
    ) -> PreAuthResultDTO:
        """Reserve a spending lease and create a persistent ledger entry."""
        with self._lock:
            result = self._governor.reserve(
                merchant_domain=merchant_domain,
                amount_cents=amount_cents,
                idempotency_key=idempotency_key,
            )
            if not result.success or not result.lease:
                return PreAuthResultDTO(
                    success=False,
                    code=result.code,
                    message=result.message,
                    amount_cents=amount_cents,
                    merchant_domain=merchant_domain,
                )

            # Record in persistent ledger
            entry = SpendingLedgerEntry(
                entry_id=f"entry_{os.urandom(8).hex()}",
                lease_id=result.lease.lease_id,
                session_id=session_id,
                task_id=task_id,
                merchant_domain=result.lease.merchant_domain,
                amount_cents=result.lease.amount_cents,
                currency=result.lease.currency,
                status="reserved",
                idempotency_key=idempotency_key,
            )
            self._ledger.record_entry(entry)

            return PreAuthResultDTO(
                success=True,
                code="APPROVED",
                message=result.message,
                lease_id=result.lease.lease_id,
                voucher=result.voucher,
                amount_cents=result.lease.amount_cents,
                merchant_domain=result.lease.merchant_domain,
                expires_at=result.lease.expires_at,
            )

    def commit_spend(
        self,
        lease_id: str,
        idempotency_key: str = "",
    ) -> dict[str, object]:
        """Commit an approved spend lease and finalize ledger entry."""
        with self._lock:
            res = self._governor.commit(lease_id=lease_id, idempotency_key=idempotency_key)
            if not res.success:
                if res.code == "LEASE_EXPIRED":
                    self._ledger.update_status(lease_id, "rejected")
                return {"success": False, "code": res.code, "message": res.message}

            # Update persistent ledger
            updated = self._ledger.update_status(
                lease_id=lease_id,
                status="committed",
                entry_hash=res.entry_hash,
                action_digest=res.action_digest,
            )
            receipt = build_receipt(
                ledger_id=updated.entry_id if updated else lease_id,
                action_digest=res.action_digest or "",
                tool_name="commerce_spend_commit",
                params={
                    "lease_id": lease_id,
                    "merchant_domain": updated.merchant_domain if updated else "",
                    "amount_cents": updated.amount_cents if updated else 0,
                    "currency": updated.currency if updated else self._governor.config.currency,
                },
                timestamp=updated.updated_at if updated else datetime.now(timezone.utc).isoformat(),
                external_confirmation=res.entry_hash or lease_id,
            )
            return {
                "success": True,
                "code": res.code,
                "message": res.message,
                "entryHash": res.entry_hash,
                "actionDigest": res.action_digest,
                "receipt": asdict(receipt),
            }

    def list_execution_receipts(
        self,
        session_id: str | None = None,
        limit: int = 50,
    ) -> list[ExecutionReceipt]:
        """Build verifiable execution receipts for committed spending ledger entries."""
        entries = self._ledger.list_entries(session_id=session_id, status="committed", limit=limit)
        return [
            build_receipt(
                ledger_id=entry.entry_id,
                action_digest=entry.action_digest or "",
                tool_name="commerce_spend_commit",
                params={
                    "lease_id": entry.lease_id,
                    "merchant_domain": entry.merchant_domain,
                    "amount_cents": entry.amount_cents,
                    "currency": entry.currency,
                },
                timestamp=entry.updated_at,
                external_confirmation=entry.entry_hash or entry.lease_id,
            )
            for entry in entries
        ]

    @staticmethod
    def evaluate_circuit_breaker(
        *,
        slippage_values: list[float] | None = None,
        net_pnl: float = 0.0,
        drawdown_hard_cap: float = 0.03,
    ) -> str:
        """Return circuit breaker state string from observed slippage and P&L readings."""
        return check_circuit_breaker(
            slippage_values=slippage_values or [],
            net_pnl=net_pnl,
            drawdown_hard_cap=drawdown_hard_cap,
        ).value

    def release_spend(self, lease_id: str) -> bool:
        """Release a reserved spend lease and mark refunded in ledger."""
        with self._lock:
            released = self._governor.release(lease_id)
            if released:
                self._ledger.update_status(lease_id, "refunded")
            return released

    def list_ledger_entries(
        self,
        session_id: str | None = None,
        limit: int = 50,
    ) -> list[SpendingLedgerEntry]:
        """Fetch audit log entries."""
        return self._ledger.list_entries(session_id=session_id, limit=limit)

    def create_virtual_card_voucher(
        self,
        merchant_domain: str,
        amount_cap_cents: int,
        ttl_seconds: int = 300,
        session_id: str = "",
    ) -> dict[str, object]:
        """Create an in-memory one-time voucher backed by a pre-authorized lease (no card is issued)."""
        with self._lock:
            pre_auth = self.pre_authorize_spend(
                merchant_domain=merchant_domain,
                amount_cents=amount_cap_cents,
                session_id=session_id or "global",
            )
            if not pre_auth.success:
                return {
                    "success": False,
                    "code": pre_auth.code,
                    "message": pre_auth.message,
                }

            now = time.time()
            rand_suffix = os.urandom(8).hex()
            clean_domain = merchant_domain.replace(".", "_").replace("*", "wildcard")
            voucher_id = f"vcard-{clean_domain}-{int(now)}-{rand_suffix}"

            voucher = VirtualCardVoucherDTO(
                voucher_id=voucher_id,
                merchant_domain=merchant_domain,
                amount_cap_cents=amount_cap_cents,
                currency=self._governor.config.currency,
                session_id=session_id,
                expires_at=now + ttl_seconds,
                status="active",
            )
            self._vouchers[voucher_id] = voucher
            return {
                "success": True,
                "code": "VOUCHER_ISSUED",
                "message": "One-time virtual card voucher successfully bound",
                "voucher": voucher.model_dump(),
                "lease_id": pre_auth.lease_id,
            }

    def resolve_virtual_card_voucher(self, voucher_id: str) -> VirtualCardVoucherDTO | None:
        """Resolve a voucher, checking validity and expiration."""
        with self._lock:
            v = self._vouchers.get(voucher_id)
            if not v:
                return None
            if time.time() > v.expires_at:
                v.status = "expired"
                return None
            if v.status != "active":
                return None
            return v

    def revoke_virtual_card_voucher(self, voucher_id: str) -> bool:
        """Revoke an active virtual card voucher."""
        with self._lock:
            v = self._vouchers.get(voucher_id)
            if v and v.status == "active":
                v.status = "revoked"
                return True
            return False


_GLOBAL_COMMERCE_BUDGET_SERVICE: CommerceBudgetService | None = None
_SERVICE_LOCK = threading.Lock()


def get_commerce_budget_service() -> CommerceBudgetService:
    """Get singleton commerce budget service."""
    global _GLOBAL_COMMERCE_BUDGET_SERVICE
    with _SERVICE_LOCK:
        if _GLOBAL_COMMERCE_BUDGET_SERVICE is None:
            _GLOBAL_COMMERCE_BUDGET_SERVICE = CommerceBudgetService()
        return _GLOBAL_COMMERCE_BUDGET_SERVICE
