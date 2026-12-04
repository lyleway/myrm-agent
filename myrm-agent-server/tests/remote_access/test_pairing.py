"""Pairing token tests."""

from __future__ import annotations

import time

import pytest

from app.config.settings import settings
from app.remote_access.pairing import (
    MOBILE_WS_PURPOSE,
    MOBILE_WS_TICKET_TTL_SECONDS,
    PAIRING_TOKEN_TTL_SECONDS,
    create_pairing_token,
    parse_pairing_token,
    rotate_pairing_key,
)

_NOW = 1_800_000_000


@pytest.fixture(autouse=True)
def _state_dir(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.database, "state_dir", str(tmp_path))


def test_pairing_token_roundtrip() -> None:
    token = create_pairing_token(chat_id="chat-123", purpose="mobile_hub")
    parsed = parse_pairing_token(token)
    assert parsed is not None
    assert parsed["chat_id"] == "chat-123"
    assert parsed["purpose"] == "mobile_hub"


def test_browser_takeover_pairing_token_roundtrip() -> None:
    token = create_pairing_token(chat_id="chat-123", purpose="browser_takeover")
    parsed = parse_pairing_token(token)
    assert parsed is not None
    assert parsed["chat_id"] == "chat-123"
    assert parsed["purpose"] == "browser_takeover"


def test_pairing_token_rejects_tamper() -> None:
    token = create_pairing_token(purpose="mobile_hub_list")
    body, sig = token.rsplit(".", 1)
    assert parse_pairing_token(f"{body}.{'x' * len(sig)}") is None


def test_rotate_pairing_key_invalidates_outstanding_tokens() -> None:
    token = create_pairing_token(chat_id="chat-1", purpose="mobile_hub")
    assert parse_pairing_token(token) is not None
    rotate_pairing_key()
    assert parse_pairing_token(token) is None
    assert parse_pairing_token(create_pairing_token(chat_id="chat-1", purpose="mobile_hub")) is not None


def _lifetime(purpose: str) -> int:
    """Seconds a token of ``purpose`` lives, measured on a clock that stands still."""
    parsed = parse_pairing_token(create_pairing_token(chat_id="chat-1", purpose=purpose))
    assert parsed is not None
    return parsed["exp"] - _NOW


def test_a_voice_ticket_lives_a_minute_and_every_other_token_an_hour(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "time", lambda: _NOW)

    assert _lifetime(MOBILE_WS_PURPOSE) == MOBILE_WS_TICKET_TTL_SECONDS == 60
    for purpose in ("mobile_hub", "browser_takeover", "mobile_hub_list"):
        assert _lifetime(purpose) == PAIRING_TOKEN_TTL_SECONDS == 3600


def test_a_voice_ticket_stops_working_when_its_minute_is_over(monkeypatch: pytest.MonkeyPatch) -> None:
    ticket = create_pairing_token(chat_id="chat-1", purpose=MOBILE_WS_PURPOSE)
    parsed = parse_pairing_token(ticket)
    assert parsed is not None

    monkeypatch.setattr(time, "time", lambda: parsed["exp"] - 1)
    assert parse_pairing_token(ticket) is not None
    monkeypatch.setattr(time, "time", lambda: parsed["exp"] + 1)
    assert parse_pairing_token(ticket) is None


def test_rotate_pairing_key_invalidates_outstanding_voice_tickets() -> None:
    ticket = create_pairing_token(chat_id="chat-1", purpose=MOBILE_WS_PURPOSE)
    rotate_pairing_key()
    assert parse_pairing_token(ticket) is None
