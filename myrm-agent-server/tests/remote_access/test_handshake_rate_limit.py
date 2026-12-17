"""The E2EE handshake takes no identity, so one source address may only start so many of them a minute.

Without the limit a single source could flood handshakes and push other devices' live sessions out of the store.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient

from app.config.settings import settings
from app.remote_access.e2ee import (
    HANDSHAKES_PER_MINUTE,
    b64url_encode,
    get_e2ee_session_store,
    handshake_limit,
    load_or_create_daemon_keypair,
)
from tests.support.e2ee_browser import E2EEBrowser
from tests.support.minimal_app import build_minimal_app

if TYPE_CHECKING:
    from httpx2 import Response  # the response type starlette's TestClient returns

_HANDSHAKE = "/api/v1/remote-access/e2ee/handshake"
_WINDOW_SECONDS = 60


class _Clock:
    """A clock the test moves, so the window passes without waiting."""

    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    moving = _Clock()
    monkeypatch.setattr(handshake_limit, "_guard", handshake_limit._new_guard(clock=moving))
    return moving


@pytest.fixture
def source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[str], TestClient]]:
    """Clients of one desktop app, each connecting from the address it is given."""
    monkeypatch.setattr(settings.database, "state_dir", str(tmp_path))
    app = build_minimal_app("remote_access")
    with ExitStack() as clients:
        yield lambda address: clients.enter_context(TestClient(app, client=(address, 50_000)))


def _handshake(client: TestClient, headers: dict[str, str] | None = None) -> Response:
    _, hello = E2EEBrowser.begin(load_or_create_daemon_keypair().public_key)
    body = {"type": "e2ee_hello", "version": 2, "msg": b64url_encode(hello)}
    return client.post(_HANDSHAKE, json=body, headers=headers)


def _use_up_the_limit(client: TestClient) -> None:
    for _ in range(HANDSHAKES_PER_MINUTE):
        assert _handshake(client).status_code == 200


def test_a_source_may_start_thirty_handshakes_a_minute() -> None:
    # The number the architecture notes promise; the other tests count with the constant.
    assert HANDSHAKES_PER_MINUTE == 30


def test_the_handshake_over_the_limit_is_refused_with_how_long_to_wait(
    source: Callable[[str], TestClient], clock: _Clock
) -> None:
    phone = source("192.168.1.50")
    _use_up_the_limit(phone)

    refused = _handshake(phone)

    assert refused.status_code == 429
    assert refused.headers["retry-after"] == str(_WINDOW_SECONDS)
    assert refused.json() == {"detail": f"Too many handshakes. Try again in {_WINDOW_SECONDS} seconds."}


def test_another_source_is_not_affected(source: Callable[[str], TestClient], clock: _Clock) -> None:
    _use_up_the_limit(source("192.168.1.50"))
    assert _handshake(source("192.168.1.50")).status_code == 429

    assert _handshake(source("192.168.1.51")).status_code == 200


def test_a_source_is_let_in_again_when_its_window_has_passed(source: Callable[[str], TestClient], clock: _Clock) -> None:
    phone = source("192.168.1.50")
    _use_up_the_limit(phone)

    clock.now += _WINDOW_SECONDS - 1
    assert _handshake(phone).status_code == 429

    clock.now += 2
    assert _handshake(phone).status_code == 200


def test_a_refused_handshake_is_not_counted(source: Callable[[str], TestClient], clock: _Clock) -> None:
    # Counting the refused ones would hold a source out for as long as it keeps knocking.
    phone = source("192.168.1.50")
    _use_up_the_limit(phone)

    clock.now += _WINDOW_SECONDS / 2
    for _ in range(HANDSHAKES_PER_MINUTE):
        assert _handshake(phone).status_code == 429

    clock.now += _WINDOW_SECONDS / 2 + 1
    assert _handshake(phone).status_code == 200


def test_a_refused_handshake_takes_no_session_slot(source: Callable[[str], TestClient], clock: _Clock) -> None:
    phone = source("192.168.1.50")
    _use_up_the_limit(phone)
    sessions_before = len(get_e2ee_session_store()._sessions)

    assert _handshake(phone).status_code == 429

    assert len(get_e2ee_session_store()._sessions) == sessions_before


def test_a_header_the_visitor_writes_does_not_change_the_source(source: Callable[[str], TestClient], clock: _Clock) -> None:
    phone = source("192.168.1.50")
    for number in range(HANDSHAKES_PER_MINUTE):
        assert _handshake(phone, {"X-Forwarded-For": f"203.0.113.{number}"}).status_code == 200

    assert _handshake(phone, {"X-Forwarded-For": "198.51.100.1"}).status_code == 429


def test_other_interfaces_are_not_limited(source: Callable[[str], TestClient], clock: _Clock) -> None:
    phone = source("192.168.1.50")
    _use_up_the_limit(phone)
    assert _handshake(phone).status_code == 429

    assert phone.get("/api/v1/remote-access/tunnel/status").status_code == 200
