"""Session cookie validity: expiry, idle timeout and signed-but-malformed values are all rejected."""

from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config.settings import settings
from app.services.webui import session
from app.services.webui.session import SESSION_TTL_SECONDS, create_session_value, parse_session_value

FAR_FUTURE = 4_102_444_800


@pytest.fixture(autouse=True)
def _state_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.database, "state_dir", str(tmp_path))


def _signed(body: bytes | dict[str, object]) -> str:
    """A cookie value carrying a genuine signature over an arbitrary body, to reach the checks behind the signature."""
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    body_b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{body_b64}.{session._sign(body_b64)}"


def test_expired_cookie_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    value = create_session_value("admin")
    assert parse_session_value(value) == "admin"

    after_expiry = time.time() + SESSION_TTL_SECONDS + 1
    monkeypatch.setattr("app.services.webui.session.time", SimpleNamespace(time=lambda: after_expiry))

    assert parse_session_value(value) is None


@pytest.mark.parametrize(
    ("idle_seconds", "limit", "accepted"),
    [(120, 60, False), (120, 300, True)],
    ids=["idle-past-limit", "idle-within-limit"],
)
def test_idle_timeout_counts_from_the_last_activity(idle_seconds: int, limit: int, accepted: bool) -> None:
    value = create_session_value("admin", last_activity=int(time.time()) - idle_seconds)

    assert (parse_session_value(value, max_idle_seconds=limit) == "admin") is accepted


def test_idle_timeout_falls_back_to_the_expiry_without_a_last_activity_stamp() -> None:
    value = _signed({"u": "admin", "exp": int(time.time()) + 60})

    assert parse_session_value(value, max_idle_seconds=30) == "admin"


@pytest.mark.parametrize(
    "body",
    [b"not json", {"u": 5, "exp": FAR_FUTURE}, {"u": "admin", "exp": "never"}],
    ids=["not-json", "username-not-a-string", "expiry-not-an-int"],
)
def test_signed_but_malformed_cookie_is_rejected(body: bytes | dict[str, object]) -> None:
    assert parse_session_value(_signed(body)) is None
