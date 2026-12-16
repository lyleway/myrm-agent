"""Tests for execution receipts."""

from __future__ import annotations

from app.services.commerce.execution_receipts import build_receipt


class TestExecutionReceipt:
    def test_receipt_has_all_fields(self) -> None:
        receipt = build_receipt(
            ledger_id="L1",
            action_digest="abc123",
            tool_name="mcp__stripe__create_payment_intent",
            params={"amount": 100, "currency": "usd"},
            timestamp="2026-12-09T10:00:00Z",
            external_confirmation="pi_3O123",
            net_pnl=-0.5,
            slippage=0.02,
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
            ledger_id="L",
            action_digest="d",
            tool_name="t",
            params=params,
            timestamp="T",
            external_confirmation="c",
        )
        r2 = build_receipt(
            ledger_id="L",
            action_digest="d",
            tool_name="t",
            params=dict(reversed(list(params.items()))),
            timestamp="T",
            external_confirmation="c",
        )
        assert r1.parameter_fingerprint == r2.parameter_fingerprint  # key order doesn't matter

    def test_non_financial_receipt_has_no_pnl(self) -> None:
        receipt = build_receipt(
            ledger_id="L2",
            action_digest="d",
            tool_name="mcp__slack__slack_post_message",
            params={"text": "hi"},
            timestamp="T",
            external_confirmation="msg-id",
        )
        assert receipt.net_pnl is None
        assert receipt.slippage is None


class TestCommitSpendReceipt:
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
