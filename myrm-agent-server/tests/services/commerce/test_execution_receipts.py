"""Tests for R12: execution receipts and circuit breaker."""

from __future__ import annotations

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