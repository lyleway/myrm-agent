"""The relay settings API: who may use it, what it validates, and that the token never comes back."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config.settings import settings
from app.remote_access.mobile_gate import pair_token_authorizes_path
from app.remote_access.pairing import (
    BROWSER_TAKEOVER_PURPOSE,
    MOBILE_HUB_CONTROL_PURPOSE,
    MOBILE_HUB_LIST_PURPOSE,
    create_pairing_token,
    parse_pairing_token,
)
from app.remote_access.relay import RelayManager
from app.remote_access.relay import manager as manager_module
from app.remote_access.relay.config import load_settings
from tests.support.minimal_app import build_minimal_app
from tests.support.relay_rig import FAST_BACKOFF

_PATH = "/api/v1/remote-access/relay"
_TOKEN = "k" * 32
_BODY = {"base_url": "https://relay.example.com", "token": _TOKEN, "enabled": False}


class _Admission:
    """Stands in for the admission layer: the test says where the request came from and who it is."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = {name.decode(): value.decode() for name, value in scope["headers"]}
            state = scope.setdefault("state", {})
            if "x-test-zone" in headers:
                state["trust_zone"] = headers["x-test-zone"]
            if "x-test-session" in headers:
                state["session_username"] = headers["x-test-session"]
        await self.app(scope, receive, send)


@pytest.fixture(autouse=True)
def _isolated_manager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.database, "state_dir", str(tmp_path))
    monkeypatch.setattr(manager_module, "_manager", RelayManager(backoff=FAST_BACKOFF))
    monkeypatch.setattr("app.api.remote_access.relay.is_sandbox", lambda: False)


@pytest.fixture
def client() -> Iterator[TestClient]:
    app = build_minimal_app("remote_access")
    app.add_middleware(_Admission)
    with TestClient(app) as test_client:
        yield test_client


_LOCAL = {"x-test-zone": "local_trusted"}
_OWNER_REMOTELY = {"x-test-zone": "remote_exposed", "x-test-session": "owner"}
_PHONE = {"x-test-zone": "remote_exposed"}


def test_the_owner_on_this_machine_saves_reads_and_forgets_the_relay(client: TestClient) -> None:
    empty = client.get(_PATH, headers=_LOCAL).json()["data"]
    assert empty == {"state": "off", "configured": False, "baseUrl": "", "deviceId": "", "linkBase": "", "error": ""}

    saved = client.put(_PATH, json=_BODY, headers=_LOCAL)
    assert saved.status_code == 200
    data = saved.json()["data"]
    assert data["configured"] is True and data["baseUrl"] == "https://relay.example.com"
    assert data["state"] == "off"
    assert len(data["deviceId"]) >= 22
    assert client.get(_PATH, headers=_LOCAL).json()["data"] == data

    cleared = client.delete(_PATH, headers=_LOCAL).json()["data"]
    assert cleared["configured"] is False and cleared["deviceId"] == ""
    assert load_settings() is None


def test_the_token_is_accepted_and_stored_but_never_returned(client: TestClient) -> None:
    responses = [
        client.put(_PATH, json=_BODY, headers=_LOCAL),
        client.get(_PATH, headers=_LOCAL),
        client.put(_PATH, json={"token": "x"}, headers=_LOCAL),
        client.put(_PATH, json={"base_url": "ftp://nope", "token": _TOKEN}, headers=_LOCAL),
    ]
    assert all(_TOKEN not in response.text for response in responses)
    stored = load_settings()
    assert stored is not None and stored.token == _TOKEN


def test_a_later_save_changes_only_what_it_names(client: TestClient) -> None:
    first = client.put(_PATH, json=_BODY, headers=_LOCAL).json()["data"]

    second = client.put(_PATH, json={"base_url": "https://other.example.com"}, headers=_LOCAL).json()["data"]

    assert second["baseUrl"] == "https://other.example.com"
    assert second["deviceId"] == first["deviceId"]
    stored = load_settings()
    assert stored is not None and stored.token == _TOKEN and not stored.enabled


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"base_url": "https://relay.example.com"}, "address and token"),
        ({"token": _TOKEN}, "address and token"),
        ({"base_url": "http://relay.example.com", "token": _TOKEN}, "https://"),
        ({"base_url": "https://relay.example.com/path", "token": _TOKEN}, "only a host"),
        ({"base_url": "https://relay.example.com", "token": "short"}, "Relay token must be"),
    ],
)
def test_a_value_the_desktop_will_not_use_is_a_400_with_the_reason_and_saves_nothing(
    client: TestClient, body: dict[str, str], message: str
) -> None:
    response = client.put(_PATH, json=body, headers=_LOCAL)

    assert response.status_code == 400
    assert message in response.json()["detail"]
    assert load_settings() is None


def test_oversized_fields_are_rejected_before_they_reach_the_manager(client: TestClient) -> None:
    assert client.put(_PATH, json={"base_url": "h" * 600, "token": _TOKEN}, headers=_LOCAL).status_code == 422
    assert client.put(_PATH, json={"base_url": "https://r.example.com", "token": "t" * 600}, headers=_LOCAL).status_code == 422


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE"])
def test_a_paired_phone_cannot_touch_the_relay_settings(client: TestClient, method: str) -> None:
    response = client.request(method, _PATH, json=_BODY if method == "PUT" else None, headers=_PHONE)

    assert response.status_code == 403
    assert "owner" in response.json()["detail"]
    assert load_settings() is None


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE"])
def test_a_request_whose_origin_is_unknown_is_treated_as_remote(client: TestClient, method: str) -> None:
    response = client.request(method, _PATH, json=_BODY if method == "PUT" else None)

    assert response.status_code == 403


def test_the_owner_signed_in_over_the_web_can_use_the_settings(client: TestClient) -> None:
    assert client.put(_PATH, json=_BODY, headers=_OWNER_REMOTELY).status_code == 200
    assert client.get(_PATH, headers=_OWNER_REMOTELY).status_code == 200
    assert client.delete(_PATH, headers=_OWNER_REMOTELY).status_code == 200


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE"])
def test_a_managed_sandbox_has_no_relay_settings(client: TestClient, method: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.api.remote_access.relay.is_sandbox", lambda: True)

    response = client.request(method, _PATH, json=_BODY if method == "PUT" else None, headers=_LOCAL)

    assert response.status_code == 403
    assert "managed" in response.json()["detail"]


@pytest.mark.parametrize(
    "path",
    [
        _PATH,
        "/api/v1/remote-access/tunnel/start",
        "/api/v1/remote-access/tunnel/stop",
        "/api/v1/remote-access/tailscale/status",
    ],
)
@pytest.mark.parametrize("purpose", [MOBILE_HUB_LIST_PURPOSE, MOBILE_HUB_CONTROL_PURPOSE, BROWSER_TAKEOVER_PURPOSE])
def test_no_pairing_token_of_any_purpose_is_accepted_for_the_owner_settings(purpose: str, path: str) -> None:
    token = create_pairing_token(chat_id=None if purpose == MOBILE_HUB_LIST_PURPOSE else "chat-1", purpose=purpose)

    assert parse_pairing_token(token) is not None
    assert pair_token_authorizes_path(token, path) is False
