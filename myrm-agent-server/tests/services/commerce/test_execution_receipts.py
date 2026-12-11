"""Tests for execution receipts and circuit breaker."""

from __future__ import annotations

import pytest

from app.services.commerce.execution_receipts import (
    CircuitBreakerState,
    build_receipt,
    check_circuit_breaker,
)


class TestExecutionReceipt:
    def test_receipt_has_all_fields(self) -> None:
        receipt = build_receipt(
            ledger_id="L1", action_digest="abc123", tool_name="mcp__stripe__create_payment_intent",
            params={"amount": 100, "currency": "usd"}, timestamp="2026-12-09T10:00:00Z",
            external_confirmation="pi_3O123", net_pnl=-0.5, slippage=0.02,
        )
        assert receipt.ledger_id == "L1"
        assert receipt.action_digest == "abc123"
        assert receipt.tool_name == "mcp__stripe__create_payment_intent"
        assert receipt.external_confirmation == "pi_3O123"  # external status, not internal assertion
        assert receipt.net_pnl == -0.5
        assert receipt.slippage == 0.02
        assert len(receipt.parameter_fingerprint) == 64  # sha256

    def test_parameter_fingerprint_deterministic(self) -> None:
        params = {"amount": 100, "currency": "usd"}
        r1 = build_receipt(
            ledger_id="L", action_digest="d", tool_name="t", params=params,
            timestamp="T", external_confirmation="c",
        )
        r2 = build_receipt(
            ledger_id="L", action_digest="d", tool_name="t", params=dict(reversed(list(params.items()))),
            timestamp="T", external_confirmation="c",
        )
        assert r1.parameter_fingerprint == r2.parameter_fingerprint  # key order doesn't matter

    def test_non_financial_receipt_has_no_pnl(self) -> None:
        receipt = build_receipt(
            ledger_id="L2", action_digest="d", tool_name="mcp__slack__slack_post_message",
            params={"text": "hi"}, timestamp="T", external_confirmation="msg-id",
        )
        assert receipt.net_pnl is None
        assert receipt.slippage is None


class TestCircuitBreaker:
    def test_active_when_normal(self) -> None:
        state = check_circuit_breaker(slippage_values=[0.01, 0.02], net_pnl=0.5, drawdown_hard_cap=0.03)
        assert state == CircuitBreakerState.ACTIVE

    def test_trips_on_slippage_anomaly(self) -> None:
        state = check_circuit_breaker(slippage_values=[0.01, 0.08], net_pnl=0.5, drawdown_hard_cap=0.03)
        assert state == CircuitBreakerState.PAUSED_CIRCUIT_BROKEN

    def test_trips_on_drawdown_hard_cap(self) -> None:
        state = check_circuit_breaker(slippage_values=[0.01], net_pnl=-0.05, drawdown_hard_cap=0.03)
        assert state == CircuitBreakerState.PAUSED_CIRCUIT_BROKEN

    def test_stays_active_within_drawdown(self) -> None:
        state = check_circuit_breaker(slippage_values=[0.01], net_pnl=-0.02, drawdown_hard_cap=0.03)
        assert state == CircuitBreakerState.ACTIVE

    def test_custom_slippage_threshold(self) -> None:
        state = check_circuit_breaker(
            slippage_values=[0.03], net_pnl=0.5, drawdown_hard_cap=0.03,
            slippage_anomaly_threshold=0.02,  # tighter threshold
        )
        assert state == CircuitBreakerState.PAUSED_CIRCUIT_BROKEN


class TestCommerceReceiptsRouterWiring:
    @staticmethod
    def _setup_temp_service(tmp_path):
        from app.commerce.budget_service import CommerceBudgetService
        from app.commerce.spending_ledger import SpendingLedgerStore

        ledger = SpendingLedgerStore(storage_path=tmp_path / "spending.json")
        return CommerceBudgetService(ledger_store=ledger)

    def test_commit_spend_returns_receipt(self, tmp_path) -> None:
        svc = self._setup_temp_service(tmp_path)
        pre = svc.pre_authorize_spend(merchant_domain="stripe.com", amount_cents=100, session_id="s-comm")
        assert pre.success and pre.lease_id is not None
        res = svc.commit_spend(lease_id=pre.lease_id)
        assert res["success"] is True
        receipt = res.get("receipt")
        assert isinstance(receipt, dict)
        assert receipt["tool_name"] == "commerce_spend_commit"
        assert receipt["net_pnl"] is None
        assert len(receipt["parameter_fingerprint"]) == 64

    @pytest.mark.asyncio
    async def test_receipts_endpoint_lists_spend_and_outbound_receipts(self, tmp_path) -> None:
        from unittest.mock import patch

        from fastapi import FastAPI
        from httpx import ASGITransport, AsyncClient
        from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

        from app.api.commerce.spending_router import router as spending_router
        from app.database.connection import get_db
        from app.database.models.base import Base
        from app.database.models.outbound_action_ledger import OutboundActionLedgerModel

        svc = self._setup_temp_service(tmp_path)
        pre = svc.pre_authorize_spend(merchant_domain="stripe.com", amount_cents=50, session_id="s-r")
        assert pre.lease_id is not None
        svc.commit_spend(lease_id=pre.lease_id)

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        async with maker() as db:
            db.add(
                OutboundActionLedgerModel(
                    id="out-r1",
                    channel="slack",
                    target="#general",
                    content_summary="ok",
                    content_hash="c" * 64,
                    session_id="s-r",
                    outcome="delivered",
                )
            )
            await db.commit()

        async def _override_db():
            async with maker() as s:
                yield s

        app = FastAPI()
        app.include_router(spending_router)
        app.dependency_overrides[get_db] = _override_db

        with patch("app.api.commerce.spending_router.get_commerce_budget_service", return_value=svc):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                resp = await client.get("/commerce/spending/receipts", params={"session_id": "s-r"})
                assert resp.status_code == 200
                data = resp.json()["data"]
                assert data["breaker_state"] == "active"
                assert len(data["receipts"]) == 2
        await engine.dispose()