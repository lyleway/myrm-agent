"""Tests for R14: unified Waiting view and atomic CAS cancel."""

from __future__ import annotations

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