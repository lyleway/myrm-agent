"""Tests for connector account binding — invalidate pending approvals on account change."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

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

    def test_corrupt_generation_string_does_not_crash(self) -> None:
        corrupt_payload: dict[str, object] = {
            "connector_binding": {
                "issuer": "slack",
                "account_fingerprint": "ws-1",
                "generation": "not-an-int",
            }
        }
        current = ConnectorAccountBinding(issuer="slack", account_fingerprint="ws-1", generation=1)
        assert invalidate_pending_for_account([("app-corrupt", corrupt_payload)], current) == ["app-corrupt"]

    def test_bind_connector_payload_infers_mcp_tool(self) -> None:
        from app.services.approvals.connector_binding import (
            bind_connector_payload,
            reset_connector_generations,
        )

        reset_connector_generations()
        payload: dict[str, object] = {"tool_name": "mcp__slack__slack_post_message"}
        bind_connector_payload(payload)
        binding = payload.get("connector_binding")
        assert isinstance(binding, dict)
        assert binding["issuer"] == "slack"
        assert binding["generation"] == 0


class TestConnectorDisconnectInvalidation:
    @pytest.mark.asyncio
    async def test_invalidate_connector_approvals_rejects_bound_only(self) -> None:
        from contextlib import asynccontextmanager
        from unittest.mock import patch

        from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

        from app.database.models.approval import ApprovalRecord
        from app.database.models.base import Base
        from app.services.approvals.connector_binding import (
            bind_connector_payload,
            invalidate_connector_approvals,
            reset_connector_generations,
        )

        reset_connector_generations()
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        @asynccontextmanager
        async def _fake_get_session():
            async with maker() as s:
                yield s

        slack_payload: dict[str, object] = {"tool_name": "mcp__slack__slack_post_message"}
        bind_connector_payload(slack_payload)
        unbound_payload: dict[str, object] = {"tool_name": "file_write_tool"}

        async with maker() as db:
            db.add(ApprovalRecord(id="app-slack", agent_id="a1", action_type="tool_call", payload=slack_payload, status="PENDING"))
            db.add(ApprovalRecord(id="app-unbound", agent_id="a1", action_type="tool_call", payload=unbound_payload, status="PENDING"))
            await db.commit()

        with (
            patch("app.database.connection.get_session", new=_fake_get_session),
            patch("app.database.factory.acquire_write_lock", new=AsyncMock()),
            patch("app.services.approvals.registry.ApprovalRegistry._publish_resolved"),
        ):
            invalidated = await invalidate_connector_approvals("slack", force_all=True)

        assert invalidated == ["app-slack"]
        async with maker() as db:
            slack_row = await db.get(ApprovalRecord, "app-slack")
            unbound_row = await db.get(ApprovalRecord, "app-unbound")
            assert slack_row is not None and slack_row.status == "REJECTED"
            assert unbound_row is not None and unbound_row.status == "PENDING"
        await engine.dispose()