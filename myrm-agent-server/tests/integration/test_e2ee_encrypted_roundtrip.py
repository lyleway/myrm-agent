"""Integration tests: the mobile remote routes behind the E2EE middleware, with a real handshake and real ciphertext.

The routes are the production ones and know nothing about E2EE; what the test client sees on the wire is what a relay
would see.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config.deploy_mode import get_deploy_mode
from app.config.settings import settings
from app.middleware.e2ee import E2EEMiddleware
from app.remote_access.e2ee import (
    E2EE_CONTENT_TYPE,
    E2EE_PAIR_CIPHERTEXT_HEADER,
    E2EE_SESSION_HEADER,
    b64url_decode,
    b64url_encode,
    load_or_create_daemon_keypair,
)
from app.remote_access.pairing import MOBILE_HUB_LIST_PURPOSE, create_pairing_token
from app.remote_access.trust_zone import TrustZone
from tests.support.e2ee_browser import E2EEBrowser
from tests.support.minimal_app import build_minimal_app

_SESSIONS = "/api/v1/remote-access/mobile/sessions"
_PAIRING_TOKEN = "/api/v1/remote-access/pairing-token"


@pytest.fixture(autouse=True)
def _local_remote_webui(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("DEPLOY_MODE", "local")
    monkeypatch.setenv("WEBUI_MODE", "true")
    monkeypatch.setenv("WEBUI_REMOTE_MODE", "true")
    monkeypatch.setattr(settings.database, "state_dir", str(tmp_path))
    get_deploy_mode.cache_clear()
    from app.platform_utils.deployment_capabilities import _reset_capabilities_cache_for_testing

    _reset_capabilities_cache_for_testing()
    yield
    get_deploy_mode.cache_clear()
    _reset_capabilities_cache_for_testing()


class _RemoteExposedZone:
    """Stands in for the admission layer that classifies where a request came from: here, from a tunnel."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            scope.setdefault("state", {})["trust_zone"] = TrustZone.REMOTE_EXPOSED.value
        await self.app(scope, receive, send)


@pytest.fixture
def client() -> Iterator[TestClient]:
    app = build_minimal_app("remote_access")
    app.add_middleware(_RemoteExposedZone)
    app.add_middleware(E2EEMiddleware)
    with TestClient(app) as test_client:
        yield test_client


def _handshake(client: TestClient) -> E2EEBrowser:
    handshake, hello = E2EEBrowser.begin(load_or_create_daemon_keypair().public_key)
    response = client.post(
        "/api/v1/remote-access/e2ee/handshake",
        json={"type": "e2ee_hello", "version": 2, "msg": b64url_encode(hello)},
    )
    assert response.status_code == 200
    return E2EEBrowser.finish(handshake, b64url_decode(response.json()["data"]["msg"]))


def test_a_sealed_pair_token_opens_the_gate_and_the_answer_comes_back_sealed(client: TestClient) -> None:
    pair_token = create_pairing_token(chat_id=None, purpose=MOBILE_HUB_LIST_PURPOSE)
    browser = _handshake(client)

    response = client.get(
        _SESSIONS,
        headers={
            E2EE_SESSION_HEADER: browser.session_id,
            E2EE_PAIR_CIPHERTEXT_HEADER: browser.pair_header("GET", _SESSIONS, pair_token),
        },
    )

    assert response.status_code == 200
    assert response.headers["content-type"] == E2EE_CONTENT_TYPE
    assert "activeSessions" not in response.text
    payload = browser.open_json("GET", _SESSIONS, response.content)
    assert payload["success"] is True  # type: ignore[index]
    assert "activeSessions" in payload["data"]  # type: ignore[index]


def test_a_request_without_the_sealed_pair_token_is_still_refused(client: TestClient) -> None:
    browser = _handshake(client)

    response = client.get(_SESSIONS, headers={E2EE_SESSION_HEADER: browser.session_id})

    assert response.status_code == 401
    assert response.headers["content-type"] == E2EE_CONTENT_TYPE
    assert browser.open_json("GET", _SESSIONS, response.content) == {"detail": "Valid pairing token or WebUI session required"}


def test_a_sealed_post_body_reaches_the_route_and_its_answer_is_sealed(client: TestClient) -> None:
    browser = _handshake(client)

    response = client.post(
        _PAIRING_TOKEN,
        headers=dict(browser.headers()),
        content=browser.body("POST", _PAIRING_TOKEN, {"purpose": MOBILE_HUB_LIST_PURPOSE}),
    )

    assert response.status_code == 200
    payload = browser.open_json("POST", _PAIRING_TOKEN, response.content)
    assert payload["data"]["token"]  # type: ignore[index]
    assert payload["data"]["token"] not in response.text  # type: ignore[index]


def test_a_captured_request_does_not_work_a_second_time(client: TestClient) -> None:
    pair_token = create_pairing_token(chat_id=None, purpose=MOBILE_HUB_LIST_PURPOSE)
    browser = _handshake(client)
    headers = {
        E2EE_SESSION_HEADER: browser.session_id,
        E2EE_PAIR_CIPHERTEXT_HEADER: browser.pair_header("GET", _SESSIONS, pair_token),
    }

    assert client.get(_SESSIONS, headers=headers).status_code == 200
    replay = client.get(_SESSIONS, headers=headers)

    assert replay.status_code == 400
    assert json.loads(replay.content) == {"detail": "E2EE decrypt failed"}
