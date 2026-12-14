"""Tests for outbound outcome follow-up — bounce check, silent pass, failure notification + todo."""

from __future__ import annotations

import pytest

from app.core.cron.adapters.outcome_followup import (
    ExpectedResult,
    OutcomeStatus,
    PendingOutcome,
    check_channel_delivery,
    check_email_bounce,
    follow_up_on_outbound,
)


class _StubLedgerRow:
    def __init__(self, outcome: str, error_detail: str = "") -> None:
        self.id = "ledger-1"
        self.outcome = outcome
        self.error_detail = error_detail


class TestEmailBounceCheck:
    def test_bounce_found_notifies(self) -> None:
        verdict = check_email_bounce(lambda t, h: "550 user not found", "@user", "abc123")
        assert verdict.status == OutcomeStatus.FAILED
        assert verdict.should_notify is True
        assert "550" in verdict.evidence

    def test_no_bounce_silent_pass(self) -> None:
        verdict = check_email_bounce(lambda t, h: None, "@user", "abc123")
        assert verdict.status == OutcomeStatus.VERIFIED
        assert verdict.should_notify is False


class TestChannelDeliveryCheck:
    def test_failed_outcome_notifies(self) -> None:
        row = _StubLedgerRow("failed", "rate limited")
        verdict = check_channel_delivery(row)
        assert verdict.status == OutcomeStatus.FAILED
        assert verdict.should_notify is True
        assert "rate limited" in verdict.evidence

    def test_delivered_silent_pass(self) -> None:
        row = _StubLedgerRow("delivered")
        verdict = check_channel_delivery(row)
        assert verdict.status == OutcomeStatus.VERIFIED
        assert verdict.should_notify is False

    def test_unconfirmed_silent_pass(self) -> None:
        """Unconfirmed is not a failure — the delivery channel hasn't proved it yet."""
        row = _StubLedgerRow("unconfirmed")
        verdict = check_channel_delivery(row)
        assert verdict.status == OutcomeStatus.VERIFIED
        assert verdict.should_notify is False


class TestFollowUpOnOutbound:
    def _pending(self, channel: str = "email") -> PendingOutcome:
        return PendingOutcome(
            ledger_id="L1", session_id="sess-1", channel=channel, target="@user",
            content_hash="h1", expected_result=ExpectedResult.NO_BOUNCE, window_hours=24,
        )

    def test_email_bounce_triggers_notify_and_todo(self) -> None:
        notifications: list[tuple] = []
        todos: list[tuple] = []
        verdicts = follow_up_on_outbound(
            [self._pending("email")],
            ledger_lookup_fn=lambda _id: _StubLedgerRow("delivered"),
            inbox_check_fn=lambda t, h: "550 not found",
            notify_fn=lambda s, m, e: notifications.append((s, m, e)),
            todo_fn=lambda s, sug: todos.append((s, sug)),
        )
        assert len(verdicts) == 1
        assert verdicts[0].status == OutcomeStatus.FAILED
        assert len(notifications) == 1  # exactly one notification
        assert len(todos) == 1  # and a todo so it doesn't disappear

    def test_normal_pass_is_silent(self) -> None:
        """Verified outcomes don't notify and don't create todos."""
        notifications: list[tuple] = []
        todos: list[tuple] = []
        verdicts = follow_up_on_outbound(
            [self._pending("slack")],
            ledger_lookup_fn=lambda _id: _StubLedgerRow("delivered"),
            inbox_check_fn=lambda t, h: None,
            notify_fn=lambda s, m, e: notifications.append((s, m, e)),
            todo_fn=lambda s, sug: todos.append((s, sug)),
        )
        assert len(verdicts) == 1
        assert verdicts[0].status == OutcomeStatus.VERIFIED
        assert len(notifications) == 0  # silent
        assert len(todos) == 0

    def test_mixed_pending_processes_all(self) -> None:
        """Multiple pending outcomes: each checked independently, failures notified individually."""
        pending = [
            self._pending("email"),
            PendingOutcome(
                ledger_id="L2", session_id="sess-2", channel="slack", target="#ch",
                content_hash="h2", expected_result=ExpectedResult.DELIVERED, window_hours=72,
            ),
        ]
        notifications: list[tuple] = []
        todos: list[tuple] = []
        verdicts = follow_up_on_outbound(
            pending,
            ledger_lookup_fn=lambda _id: _StubLedgerRow("delivered"),
            inbox_check_fn=lambda t, h: "bounce" if t == "@user" else None,
            notify_fn=lambda s, m, e: notifications.append((s, m, e)),
            todo_fn=lambda s, sug: todos.append((s, sug)),
        )
        assert len(verdicts) == 2
        assert verdicts[0].status == OutcomeStatus.FAILED  # email bounced
        assert verdicts[1].status == OutcomeStatus.VERIFIED  # slack delivered
        assert len(notifications) == 1
        assert len(todos) == 1


class TestOutcomeFollowupEnqueueAndSweep:
    @pytest.mark.asyncio
    async def test_sweep_notifies_failed_row_once_and_silences_delivered(self) -> None:
        from unittest.mock import AsyncMock, patch

        from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

        from app.core.cron.adapters.outcome_followup import (
            clear_pending_outcomes,
            enqueue_pending_outcome,
            list_pending_outcomes,
            run_outbound_followup_sweep,
        )
        from app.database.models.base import Base
        from app.database.models.outbound_action_ledger import OutboundActionLedgerModel

        clear_pending_outcomes()
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        async with maker() as db:
            db.add(
                OutboundActionLedgerModel(
                    id="led-fail-1",
                    channel="slack",
                    target="#alerts",
                    content_summary="msg",
                    content_hash="a" * 64,
                    session_id="sess-f",
                    outcome="failed",
                    error_detail="webhook 500",
                )
            )
            db.add(
                OutboundActionLedgerModel(
                    id="led-ok-1",
                    channel="slack",
                    target="#general",
                    content_summary="ok",
                    content_hash="b" * 64,
                    session_id="sess-ok",
                    outcome="delivered",
                )
            )
            await db.commit()

        enqueue_pending_outcome(
            PendingOutcome(
                ledger_id="led-fail-1",
                session_id="sess-f",
                channel="slack",
                target="#alerts",
                content_hash="a" * 64,
                expected_result=ExpectedResult.DELIVERED,
                window_hours=24,
            )
        )
        assert len(list_pending_outcomes()) == 1

        with (
            patch("app.platform_utils.get_session_factory", return_value=maker),
            patch(
                "app.services.infra.system_notification.SystemNotificationService.create_notification",
                new=AsyncMock(),
            ) as notify_mock,
        ):
            verdicts = await run_outbound_followup_sweep()
            assert len(verdicts) == 2
            notify_mock.assert_awaited_once()
            assert list_pending_outcomes() == []

            # Second sweep must be idempotent (settled rows do not re-notify)
            verdicts_2 = await run_outbound_followup_sweep()
            assert verdicts_2 == []
            notify_mock.assert_awaited_once()

        clear_pending_outcomes()
        await engine.dispose()