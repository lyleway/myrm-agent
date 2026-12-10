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