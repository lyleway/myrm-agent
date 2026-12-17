"""Pairing token tests."""

from __future__ import annotations

import base64
import time
from pathlib import Path

import pytest

from app.config.settings import settings
from app.remote_access.pairing import (
    MOBILE_WS_PURPOSE,
    MOBILE_WS_TICKET_TTL_SECONDS,
    PAIRING_TOKEN_TTL_SECONDS,
    _sign,
    create_pairing_token,
    parse_pairing_token,
    refresh_pairing_token,
    rotate_pairing_key,
)

_NOW = 1_800_000_000
_FAR_FUTURE = 4_000_000_000


@pytest.fixture(autouse=True)
def _state_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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


def _signed(claims: bytes) -> str:
    """A token carrying ``claims`` under the server's own signature, so the claims are the only thing that can be wrong.

    The public API only mints well-formed claims; the signer is the one way to reach the decoder's checks on the rest.
    """
    payload = base64.urlsafe_b64encode(claims).decode("ascii").rstrip("=")
    return f"{payload}.{_sign(payload)}"


def test_the_signer_helper_makes_tokens_the_server_accepts() -> None:
    parsed = parse_pairing_token(_signed(f'{{"chat_id":null,"purpose":"mobile_hub_list","exp":{_FAR_FUTURE}}}'.encode()))

    assert parsed == {"chat_id": None, "purpose": "mobile_hub_list", "exp": _FAR_FUTURE}


@pytest.mark.parametrize(
    "claims",
    [
        pytest.param(b"not json", id="not-json"),
        pytest.param(b"\x80\x81", id="not-text"),
        pytest.param(b'["mobile_hub_list"]', id="not-an-object"),
        pytest.param(b'{"chat_id":null,"purpose":"mobile_hub_list","exp":"soon"}', id="expiry-not-a-number"),
        pytest.param(f'{{"chat_id":7,"purpose":"mobile_hub","exp":{_FAR_FUTURE}}}'.encode(), id="chat-not-a-string"),
        pytest.param(f'{{"chat_id":null,"purpose":5,"exp":{_FAR_FUTURE}}}'.encode(), id="purpose-not-a-string"),
    ],
)
def test_a_signed_token_with_malformed_claims_is_no_token(claims: bytes) -> None:
    token = _signed(claims)

    assert parse_pairing_token(token) is None
    assert refresh_pairing_token(token) is None
