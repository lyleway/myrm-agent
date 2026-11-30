"""Integration tests for the E2EE handshake HTTP API."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config.settings import settings
from app.remote_access.e2ee import b64url_decode, b64url_encode, generate_keypair, load_or_create_daemon_keypair
from tests.support.e2ee_browser import E2EEBrowser
from tests.support.minimal_app import build_minimal_app

_HANDSHAKE = "/api/v1/remote-access/e2ee/handshake"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(settings.database, "state_dir", str(tmp_path))
    with TestClient(build_minimal_app("remote_access")) as test_client:
        yield test_client


def test_the_daemon_does_not_hand_out_its_key_to_whoever_asks(client: TestClient) -> None:
    # The key pins the desktop: a phone takes it from the pairing link's fragment, so an answer from the network would
    # only let whatever sits on the path pose as the desktop.
    assert client.get("/api/v1/remote-access/e2ee/public-key").status_code == 404


def test_a_handshake_gives_the_browser_a_session_whose_id_travels_encrypted(client: TestClient) -> None:
    handshake, hello = E2EEBrowser.begin(load_or_create_daemon_keypair().public_key)

    response = client.post(_HANDSHAKE, json={"type": "e2ee_hello", "version": 2, "msg": b64url_encode(hello)})

    assert response.status_code == 200
    data = response.json()["data"]
    assert set(data) == {"type", "version", "msg"}
    assert (data["type"], data["version"]) == ("e2ee_ready", 2)
    browser = E2EEBrowser.finish(handshake, b64url_decode(data["msg"]))
    assert browser.session_id
    assert browser.session_id not in response.text


def test_a_browser_that_pinned_another_key_is_refused(client: TestClient) -> None:
    other_public, _ = generate_keypair()
    _, hello = E2EEBrowser.begin(other_public)

    response = client.post(_HANDSHAKE, json={"type": "e2ee_hello", "version": 2, "msg": b64url_encode(hello)})

    assert response.status_code == 400
    assert response.json() == {"detail": "E2EE handshake failed"}


@pytest.mark.parametrize(
    "body",
    [
        {"type": "e2ee_hello", "key": "A" * 43},  # the previous protocol: a bare public key
        {"type": "e2ee_hello", "version": 1, "msg": "A" * 64},
        {"type": "e2ee_hello", "version": 3, "msg": "A" * 64},
        {"type": "e2ee_hello", "version": 2},
        {"type": "e2ee_hello"},
    ],
)
def test_a_browser_of_another_protocol_version_is_told_to_upgrade(client: TestClient, body: dict[str, object]) -> None:
    response = client.post(_HANDSHAKE, json=body)

    assert response.status_code == 426
    assert response.headers["upgrade"] == "myrm-e2ee/2"
    assert response.json()["detail"] == {
        "code": "e2ee_upgrade_required",
        "message": "E2EE protocol version 2 is required",
        "supported": [2],
    }


def test_a_hello_of_another_type_is_refused(client: TestClient) -> None:
    response = client.post(_HANDSHAKE, json={"type": "something_else", "version": 2, "msg": "A" * 64})

    assert response.status_code == 400
