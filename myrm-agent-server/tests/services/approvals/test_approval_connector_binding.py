"""Tests for connector account binding: a connection change rejects the pending approvals bound to its issuer."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.database.models.approval import ApprovalRecord
from app.database.models.base import Base
from app.services.approvals.connector_binding import (
    bind_approval_to_connector,
    bind_connector_payload,
    infer_connector_issuer,
    invalidate_connector_approvals,
)

SessionMaker = async_sessionmaker[AsyncSession]


def _bound_payload(issuer: str) -> dict[str, object]:
    return bind_approval_to_connector({"tool_name": f"mcp__{issuer}__send"}, issuer)


def _pending(approval_id: str, payload: dict[str, object], status: str = "PENDING") -> ApprovalRecord:
    return ApprovalRecord(id=approval_id, agent_id="agent-1", action_type="tool_call", payload=payload, status=status)


async def _statuses(maker: SessionMaker) -> dict[str, str]:
    async with maker() as db:
        rows = (await db.execute(select(ApprovalRecord))).scalars().all()
    return {row.id: row.status for row in rows}


@pytest_asyncio.fixture
async def approval_db() -> AsyncIterator[SessionMaker]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker: SessionMaker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    @asynccontextmanager
    async def _fake_get_session() -> AsyncIterator[AsyncSession]:
        async with maker() as session:
            yield session

    with (
        patch("app.database.connection.get_session", new=_fake_get_session),
        patch("app.database.factory.acquire_write_lock", new=AsyncMock()),
        patch("app.services.approvals.registry.ApprovalRegistry._publish_resolved"),
    ):
        yield maker
    await engine.dispose()


class TestBinding:
    def test_bind_marks_payload_with_issuer(self) -> None:
        payload: dict[str, object] = {"tool_name": "mcp__slack__slack_post_message"}
        bind_approval_to_connector(payload, "slack")
        assert payload == {"tool_name": "mcp__slack__slack_post_message", "connector_binding": {"issuer": "slack"}}

    def test_bind_connector_payload_infers_mcp_issuer(self) -> None:
        payload: dict[str, object] = {"tool_name": "mcp__slack__slack_post_message"}
        bind_connector_payload(payload)
        assert payload["connector_binding"] == {"issuer": "slack"}

    def test_bind_connector_payload_leaves_local_tool_unbound(self) -> None:
        payload: dict[str, object] = {"tool_name": "file_write_tool"}
        bind_connector_payload(payload)
        assert "connector_binding" not in payload

    def test_google_workspace_action_infers_its_issuer(self) -> None:
        assert infer_connector_issuer({"tool_name": "gmail_send_tool"}, "google_workspace") == "google_workspace"


class TestInvalidateConnectorApprovals:
    @pytest.mark.asyncio
    async def test_rejects_only_pending_approvals_bound_to_the_issuer(self, approval_db: SessionMaker) -> None:
        async with approval_db() as db:
            db.add_all(
                [
                    _pending("app-slack", _bound_payload("slack")),
                    _pending("app-notion", _bound_payload("notion")),
                    _pending("app-unbound", {"tool_name": "file_write_tool"}),
                    _pending("app-settled", _bound_payload("slack"), status="APPROVED"),
                ]
            )
            await db.commit()

        assert await invalidate_connector_approvals("slack") == ["app-slack"]
        assert await _statuses(approval_db) == {
            "app-slack": "REJECTED",
            "app-notion": "PENDING",
            "app-unbound": "PENDING",
            "app-settled": "APPROVED",
        }

    @pytest.mark.asyncio
    async def test_rejection_records_the_connection_change(self, approval_db: SessionMaker) -> None:
        async with approval_db() as db:
            db.add(_pending("app-slack", _bound_payload("slack")))
            await db.commit()

        await invalidate_connector_approvals("slack")

        async with approval_db() as db:
            row = await db.get(ApprovalRecord, "app-slack")
        assert row is not None
        assert row.reason == "Connector 'slack' disconnected or account changed"
        assert row.resolved_at is not None

    @pytest.mark.asyncio
    async def test_approval_raised_after_a_change_is_rejected_by_the_next_change(self, approval_db: SessionMaker) -> None:
        assert await invalidate_connector_approvals("slack") == []

        async with approval_db() as db:
            db.add(_pending("app-later", _bound_payload("slack")))
            await db.commit()

        assert await invalidate_connector_approvals("slack") == ["app-later"]

    @pytest.mark.asyncio
    async def test_rows_bound_with_the_earlier_marker_fields_are_still_rejected(self, approval_db: SessionMaker) -> None:
        legacy_payload: dict[str, object] = {
            "tool_name": "mcp__slack__send",
            "connector_binding": {"issuer": "slack", "account_fingerprint": "ws-1", "generation": 3},
        }
        async with approval_db() as db:
            db.add(_pending("app-legacy", legacy_payload))
            await db.commit()

        assert await invalidate_connector_approvals("slack") == ["app-legacy"]

    @pytest.mark.asyncio
    async def test_empty_issuer_rejects_nothing(self, approval_db: SessionMaker) -> None:
        async with approval_db() as db:
            db.add(_pending("app-unbound", {"tool_name": "file_write_tool"}))
            await db.commit()

        assert await invalidate_connector_approvals("") == []
        assert await _statuses(approval_db) == {"app-unbound": "PENDING"}
