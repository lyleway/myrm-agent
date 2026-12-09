"""Tests for R5: connector account binding — invalidate pending approvals on account change."""

from __future__ import annotations

from app.services.approvals.connector_binding import (
    ConnectorAccountBinding,
    bind_approval_to_connector,
    invalidate_pending_for_account,
    should_invalidate,
)


class TestBindApproval:
    def test_binding_attaches_to_payload(self) -> None:
        payload: dict[str, object] = {"tool_name": "mcp__slack__slack_post_message"}
        binding = ConnectorAccountBinding(issuer="slack.com", account_fingerprint="ws-123", generation=0)
        result = bind_approval_to_connector(payload, binding)
        assert result["connector_binding"]["issuer"] == "slack.com"
        assert result["connector_binding"]["account_fingerprint"] == "ws-123"
        assert result["connector_binding"]["generation"] == 0
        assert result["tool_name"] == "mcp__slack__slack_post_message"


class TestShouldInvalidate:
    def test_same_account_same_generation_not_stale(self) -> None:
        stored = {"issuer": "slack.com", "account_fingerprint": "ws-123", "generation": 0}
        current = ConnectorAccountBinding(issuer="slack.com", account_fingerprint="ws-123", generation=0)
        assert should_invalidate(stored, current) is False

    def test_different_fingerprint_stale(self) -> None:
        stored = {"issuer": "slack.com", "account_fingerprint": "ws-old", "generation": 0}
        current = ConnectorAccountBinding(issuer="slack.com", account_fingerprint="ws-new", generation=1)
        assert should_invalidate(stored, current) is True

    def test_same_fingerprint_higher_generation_stale(self) -> None:
        """Reconnecting the same account still invalidates: the approval was for a different connection context."""
        stored = {"issuer": "slack.com", "account_fingerprint": "ws-123", "generation": 0}
        current = ConnectorAccountBinding(issuer="slack.com", account_fingerprint="ws-123", generation=1)
        assert should_invalidate(stored, current) is True

    def test_unbound_approval_not_stale(self) -> None:
        current = ConnectorAccountBinding(issuer="slack.com", account_fingerprint="ws-123", generation=5)
        assert should_invalidate(None, current) is False


class TestInvalidatePending:
    def test_stale_approvals_invalidated(self) -> None:
        binding_old = ConnectorAccountBinding(issuer="slack.com", account_fingerprint="ws-old", generation=0)
        payload1: dict[str, object] = {"tool_name": "send"}
        bind_approval_to_connector(payload1, binding_old)
        current = ConnectorAccountBinding(issuer="slack.com", account_fingerprint="ws-new", generation=1)
        result = invalidate_pending_for_account([("app-1", payload1)], current)
        assert result == ["app-1"]

    def test_fresh_approvals_survive(self) -> None:
        binding_fresh = ConnectorAccountBinding(issuer="slack.com", account_fingerprint="ws-123", generation=1)
        payload: dict[str, object] = {"tool_name": "send"}
        bind_approval_to_connector(payload, binding_fresh)
        current = ConnectorAccountBinding(issuer="slack.com", account_fingerprint="ws-123", generation=1)
        result = invalidate_pending_for_account([("app-1", payload)], current)
        assert result == []

    def test_unbound_approvals_survive(self) -> None:
        payload: dict[str, object] = {"tool_name": "send"}  # no binding attached
        current = ConnectorAccountBinding(issuer="slack.com", account_fingerprint="ws-123", generation=1)
        result = invalidate_pending_for_account([("app-1", payload)], current)
        assert result == []

    def test_mixed_pending_only_stale_invalidated(self) -> None:
        binding_old = ConnectorAccountBinding(issuer="slack.com", account_fingerprint="ws-old", generation=0)
        stale_payload: dict[str, object] = {"tool_name": "a"}
        bind_approval_to_connector(stale_payload, binding_old)

        binding_fresh = ConnectorAccountBinding(issuer="slack.com", account_fingerprint="ws-new", generation=1)
        fresh_payload: dict[str, object] = {"tool_name": "b"}
        bind_approval_to_connector(fresh_payload, binding_fresh)

        current = ConnectorAccountBinding(issuer="slack.com", account_fingerprint="ws-new", generation=1)
        result = invalidate_pending_for_account(
            [("stale-1", stale_payload), ("fresh-1", fresh_payload)], current
        )
        assert result == ["stale-1"]  # only the stale one was invalidated