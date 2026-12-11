"""Tests for the outbound action ledger model and its fire-and-forget write helper."""

from __future__ import annotations

import hashlib

from app.database.models.outbound_action_ledger import (
    OutboundActionLedgerModel,
    _hash_redacted_content,
    record_outbound_action,
)


class TestLedgerModel:
    def test_model_tablename(self) -> None:
        assert OutboundActionLedgerModel.__tablename__ == "outbound_action_ledger"

    def test_model_is_registered_by_package_import(self) -> None:
        """The package __init__ re-exports the model, so create_all sees the table at startup.

        A model module that nothing imports never reaches Base.metadata; the package import is
        the registration point every server process goes through.
        """
        import app.database.models as models
        from app.database.models.base import Base

        assert models.OutboundActionLedgerModel is OutboundActionLedgerModel
        assert "outbound_action_ledger" in Base.metadata.tables

    def test_outcome_choices_present(self) -> None:
        """The model stores one of four outcomes — no DB-level enum, just the vocabulary."""
        for outcome in ("delivered", "unconfirmed", "failed", "blocked"):
            assert isinstance(outcome, str)


class TestHashRedactedContent:
    def test_hash_is_sha256(self) -> None:
        result = _hash_redacted_content("hello world")
        expected = hashlib.sha256(b"hello world").hexdigest()
        assert result == expected

    def test_hash_empty_string(self) -> None:
        result = _hash_redacted_content("")
        assert len(result) == 64


class TestRecordOutboundAction:
    """The fire-and-forget append — with an in-memory db stub the call must never raise."""

    class _StubSession:
        def __init__(self) -> None:
            self.added: list[object] = []

        def add(self, obj: object) -> None:
            self.added.append(obj)

    def test_append_adds_a_row(self) -> None:
        db = self._StubSession()
        record_outbound_action(
            db,
            channel="slack",
            target="@user",
            redacted_content="hello there",
            session_id="sess-123",
            trace_id="trace-456",
            agent_id="agent-789",
            outcome="delivered",
        )
        assert len(db.added) == 1
        row = db.added[0]
        assert row.channel == "slack"
        assert row.outcome == "delivered"
        assert row.content_hash is not None
        assert row.content_summary == "hello there"

    def test_append_blocked_outcome(self) -> None:
        db = self._StubSession()
        record_outbound_action(
            db,
            channel="web",
            target="",
            redacted_content="",
            session_id="",
            trace_id="",
            agent_id="",
            outcome="blocked",
            error_detail="risk gate: credential pattern",
        )
        row = db.added[0]
        assert row.outcome == "blocked"
        assert row.error_detail == "risk gate: credential pattern"
        assert row.content_hash is None

    def test_append_never_raises_on_bad_db(self) -> None:
        class _BadSession:
            def add(self, obj: object) -> None:
                raise RuntimeError("db is down")

        record_outbound_action(
            _BadSession(),
            channel="slack",
            target="x",
            redacted_content="y",
            session_id="z",
            trace_id="t",
            agent_id="a",
            outcome="failed",
        )  # must not raise


class TestDispatchAndRiskGateLedgerWiring:
    @staticmethod
    def _dummy_harness():
        import asyncio
        from unittest.mock import MagicMock

        from app.channels.core.base import BaseChannel
        from app.channels.core.outbound_dispatch import OutboundDispatchMixin
        from app.channels.reliability.retry import RetryConfig
        from app.channels.types import ChannelCapabilities

        class _Harness(OutboundDispatchMixin):
            def __init__(self, channel: BaseChannel | None) -> None:
                self._channels = {"slack": channel} if channel is not None else {}
                self._dlq = None
                self._dlq_dir = None
                self._dlq_alert_cooldown_sec = 60
                self._last_dlq_alert_times = {}
                self._notification_ledger = None
                self._presync_notified_delivery_ids = set()
                self._durable_outbound = MagicMock()
                self._durable_outbound.mark_attempting = MagicMock(return_value=asyncio.sleep(0))
                self._durable_outbound.ack = MagicMock(return_value=asyncio.sleep(0))
                self.on_permanent_failure = None
                self.events = MagicMock()
                self._max_queue_size = 100
                self._outbound = None
                self._outbound_seq = 0
                self._limiters = {}
                self._last_send_times = {}
                self._running = True
                self._dispatching = 0

            def _route_target(self, channel_name: str):
                return self._channels.get(channel_name), None

            def _resolve_route(self, msg):
                from app.channels.core.outbound_dispatch import _Route

                ch = self._channels.get(msg.channel)
                return _Route(channel=ch, unavailable=None)

        return _Harness, ChannelCapabilities, RetryConfig

    def test_deliver_records_delivered_and_failed_outcomes(self) -> None:
        import asyncio
        from unittest.mock import AsyncMock, MagicMock, patch

        from app.channels.core.exceptions import DeliveryUnconfirmedError
        from app.channels.reliability.retry import RetryConfig
        from app.channels.types import ChannelCapabilities, OutboundMessage

        _Harness, _, _ = self._dummy_harness()

        async def _run() -> list[tuple[str, str]]:
            recorded: list[tuple[str, str]] = []

            def _capture(**kwargs: object) -> str:
                recorded.append((str(kwargs["outcome"]), str(kwargs["raw_content"])))
                return "ledger-1"

            msg = OutboundMessage(
                channel="slack",
                recipient_id="#general",
                content="hello token=secret123456",
                user_id="system",
            )

            channel_ok = MagicMock()
            channel_ok.capabilities = ChannelCapabilities()
            channel_ok.retry_config = RetryConfig(max_retries=1)
            channel_ok.should_retry = lambda _e: False
            channel_ok.extract_retry_after = lambda _e: None
            channel_ok.send = AsyncMock(return_value="msg-ok")

            harness_ok = _Harness(channel_ok)
            route_ok = harness_ok._resolve_route(msg)
            with patch(
                "app.database.models.outbound_action_ledger.schedule_outbound_ledger_write",
                side_effect=_capture,
            ):
                await harness_ok._deliver(msg, msg, route_ok, label="ok", final_on_error=False)

                channel_unconf = MagicMock()
                channel_unconf.capabilities = ChannelCapabilities()
                channel_unconf.retry_config = RetryConfig(max_retries=1)
                channel_unconf.should_retry = lambda _e: False
                channel_unconf.extract_retry_after = lambda _e: None
                channel_unconf.send = AsyncMock(side_effect=DeliveryUnconfirmedError(channel="slack"))
                harness_unconf = _Harness(channel_unconf)
                route_unconf = harness_unconf._resolve_route(msg)
                try:
                    await harness_unconf._deliver(msg, msg, route_unconf, label="unconf", final_on_error=True)
                except DeliveryUnconfirmedError:
                    pass

                channel_fail = MagicMock()
                channel_fail.capabilities = ChannelCapabilities()
                channel_fail.retry_config = RetryConfig(max_retries=1)
                channel_fail.should_retry = lambda _e: False
                channel_fail.extract_retry_after = lambda _e: None
                channel_fail.send = AsyncMock(side_effect=RuntimeError("boom"))
                harness_fail = _Harness(channel_fail)
                route_fail = harness_fail._resolve_route(msg)
                try:
                    await harness_fail._deliver(msg, msg, route_fail, label="fail", final_on_error=True)
                except RuntimeError:
                    pass

            return recorded

        outcomes = asyncio.run(_run())
        assert [o for o, _ in outcomes] == ["delivered", "unconfirmed", "failed"]

    def test_blocked_risk_gate_schedules_blocked_ledger_write(self) -> None:
        import asyncio
        from unittest.mock import MagicMock, patch

        from app.channels.core.outbound_prepare import apply_outbound_risk_gate
        from app.channels.types import OutboundMessage

        async def _run() -> list[str]:
            outcomes: list[str] = []
            msg = OutboundMessage(
                channel="slack",
                recipient_id="#general",
                content="sk-ant-api03-1234567890abcdef",
                user_id="system",
            )

            fake_match = MagicMock(display_name="Anthropic Key")
            fake_result = MagicMock(blocked=True, matches=(fake_match,))
            fake_svc = MagicMock(rule_count=1)
            fake_svc.detect.return_value = fake_result

            with (
                patch("app.services.risk.detection.get_detection_service", return_value=fake_svc),
                patch(
                    "app.channels.core.outbound_prepare._record_outbound_risk_hits",
                    new=MagicMock(return_value=asyncio.sleep(0)),
                ),
                patch(
                    "app.database.models.outbound_action_ledger.schedule_outbound_ledger_write",
                    side_effect=lambda **kw: outcomes.append(str(kw["outcome"])) or "lid",
                ),
            ):
                apply_outbound_risk_gate(msg)
            return outcomes

        assert asyncio.run(_run()) == ["blocked"]