"""Tests for the unified Waiting view and atomic CAS cancel."""

from __future__ import annotations

import pytest

from app.services.approvals.waiting_view import (
    CancelOutcome,
    WaitingKind,
    cancel_outbound,
    list_waiting,
)


class TestListView:
    def test_three_sources_aggregate(self) -> None:
        entries = list_waiting(
            pending_drafts=[("draft-1", "PENDING_HUMAN_RELEASE", "#general", "hello team")],
            queued_deliveries=[("delivery-1", "ATTEMPTING", "@user", "queued message")],
            triggered_timers=[("timer-1", "PENDING", "cron-job", "next run summary")],
        )
        assert len(entries) == 3
        assert entries[0].kind == WaitingKind.DRAFT
        assert entries[1].kind == WaitingKind.DELIVERY
        assert entries[2].kind == WaitingKind.TIMER
        assert entries[0].source_id == "draft-1"
        assert entries[0].status == "PENDING_HUMAN_RELEASE"

    def test_empty_sources_return_empty(self) -> None:
        assert list_waiting(pending_drafts=[], queued_deliveries=[], triggered_timers=[]) == []

    def test_summary_truncated(self) -> None:
        long_summary = "x" * 500
        entries = list_waiting(
            pending_drafts=[("d1", "PENDING", "t", long_summary)],
            queued_deliveries=[],
            triggered_timers=[],
        )
        assert len(entries[0].summary) == 200

    def test_view_is_read_only(self) -> None:
        """The view reads the caller's data; it has no writes to any storage."""
        drafts = [("d1", "PENDING", "t", "s")]
        deliveries = [("m1", "QUEUED", "t", "s")]
        timers = [("t1", "PENDING", "t", "s")]
        before = (list(drafts), list(deliveries), list(timers))
        list_waiting(pending_drafts=drafts, queued_deliveries=deliveries, triggered_timers=timers)
        after = (list(drafts), list(deliveries), list(timers))
        assert before == after  # inputs unchanged


class TestCancelOutbound:
    def test_cancel_wins(self) -> None:
        def always_cancel(source_id: str) -> bool:
            return True
        result = cancel_outbound(always_cancel, "delivery-1")
        assert result == CancelOutcome.CANCELLED

    def test_cancel_loses_race(self) -> None:
        def already_sent(source_id: str) -> bool:
            return False  # the record had already entered the commit phase
        result = cancel_outbound(already_sent, "delivery-1")
        assert result == CancelOutcome.ALREADY_SENT_LOST_RACE

    def test_outcomes_are_mutually_exclusive(self) -> None:
        """The CAS has a winner: exactly one outcome, never both."""
        outcomes = set()
        for cancel_result in (True, False):
            def fn(_id: str, r: bool = cancel_result) -> bool:
                return r
            outcomes.add(cancel_outbound(fn, "x"))
        assert CancelOutcome.CANCELLED in outcomes
        assert CancelOutcome.ALREADY_SENT_LOST_RACE in outcomes
        assert len(outcomes) == 2

    def test_cancel_fn_receives_source_id(self) -> None:
        received: list[str] = []
        def track(source_id: str) -> bool:
            received.append(source_id)
            return True
        cancel_outbound(track, "my-record-id")
        assert received == ["my-record-id"]


class TestWaitingRoutesAndCasWiring:
    @pytest.mark.asyncio
    async def test_waiting_routes_list_and_cancel_draft_and_delivery(self, tmp_path) -> None:
        from contextlib import asynccontextmanager
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        from fastapi import FastAPI
        from httpx import ASGITransport, AsyncClient
        from myrm_agent_harness.infra.delivery.storage import QueuedDelivery, save_delivery
        from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

        from app.api.approvals.router import router as approvals_router
        from app.channels.reliability.durable_outbound import DurableOutboundGate
        from app.database.models.approval import ApprovalRecord
        from app.database.models.base import Base

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        @asynccontextmanager
        async def _fake_get_session():
            async with maker() as s:
                yield s

        async with maker() as db:
            db.add(
                ApprovalRecord(
                    id="draft-w1",
                    agent_id="a1",
                    action_type="outbound_draft",
                    payload={"recipient_id": "#ops", "draft_content": "pending body"},
                    status="PENDING",
                )
            )
            await db.commit()

        gate = DurableOutboundGate(tmp_path)
        await save_delivery(
            QueuedDelivery(
                id="deliv-pending",
                channel="slack",
                recipient="#ops",
                content={"content": "queued hello"},
                enqueued_at=1.0,
                phase="pending",
            ),
            base_dir=tmp_path,
        )
        await save_delivery(
            QueuedDelivery(
                id="deliv-attempting",
                channel="slack",
                recipient="#ops",
                content={"content": "inflight hello"},
                enqueued_at=2.0,
                phase="attempting",
            ),
            base_dir=tmp_path,
        )

        from myrm_agent_harness.toolkits.cron.types import JobStatus

        fake_gateway = SimpleNamespace(bus=SimpleNamespace(_durable_outbound=gate))
        fake_jobs = [
            SimpleNamespace(
                id="cron-active",
                status=JobStatus.ACTIVE,
                name="morning digest",
                delivery=SimpleNamespace(target="#alerts", channel="slack"),
            ),
            SimpleNamespace(
                id="cron-paused",
                status=JobStatus.PAUSED,
                name="paused job",
                delivery=SimpleNamespace(target="#alerts", channel="slack"),
            ),
        ]
        fake_store = SimpleNamespace(list_jobs=AsyncMock(return_value=fake_jobs))

        app = FastAPI()
        app.include_router(approvals_router)

        with (
            patch("app.database.connection.get_session", new=_fake_get_session),
            patch("app.database.factory.acquire_write_lock", new=AsyncMock()),
            patch("app.core.channel_bridge.channel_gateway", new=fake_gateway),
            patch("app.core.cron.adapters.setup.get_cron_store", return_value=fake_store),
            patch("app.services.approvals.registry.ApprovalRegistry._publish_resolved"),
            patch("app.services.approvals.outbound_draft._close_placeholder", new=AsyncMock()),
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                list_resp = await client.get("/approvals/waiting")
                assert list_resp.status_code == 200
                fake_store.list_jobs.assert_awaited_once_with()
                entries = list_resp.json()["entries"]
                assert {e["source_id"] for e in entries} == {"draft-w1", "deliv-pending", "deliv-attempting", "cron-active"}

                cancel_pending = await client.post("/approvals/waiting/delivery/deliv-pending/cancel")
                assert cancel_pending.status_code == 200
                assert cancel_pending.json()["outcome"] == "cancelled"

                cancel_attempting = await client.post("/approvals/waiting/delivery/deliv-attempting/cancel")
                assert cancel_attempting.status_code == 200
                assert cancel_attempting.json()["outcome"] == "already_sent_lost_race"

                cancel_draft = await client.post("/approvals/waiting/draft/draft-w1/cancel")
                assert cancel_draft.status_code == 200
                assert cancel_draft.json()["outcome"] == "cancelled"

                cancel_draft_again = await client.post("/approvals/waiting/draft/draft-w1/cancel")
                assert cancel_draft_again.status_code == 200
                assert cancel_draft_again.json()["outcome"] == "already_sent_lost_race"

                cancel_timer = await client.post("/approvals/waiting/timer/cron-1/cancel")
                assert cancel_timer.status_code == 400

        await engine.dispose()