"""Integration tests for the E2EE handshake HTTP API."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config.settings import settings
from app.remote_access.e2ee import (
    E2EE_ALGORITHM,
    E2EE_PROTOCOL_VERSION,
    b64url_decode,
    b64url_encode,
    generate_keypair,
    public_key_from_b64,
)
from tests.support.e2ee_browser import E2EEBrowser
from tests.support.minimal_app import build_minimal_app

_PUBLIC_KEY = "/api/v1/remote-access/e2ee/public-key"
_HANDSHAKE = "/api/v1/remote-access/e2ee/handshake"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(settings.database, "state_dir", str(tmp_path))
    with TestClient(build_minimal_app("remote_access")) as test_client:
        yield test_client


def _server_public_key(client: TestClient) -> bytes:
    return public_key_from_b64(client.get(_PUBLIC_KEY).json()["data"]["publicKeyB64"])


def test_public_key_names_the_protocol_and_its_version(client: TestClient) -> None:
    response = client.get(_PUBLIC_KEY)

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["algorithm"] == E2EE_ALGORITHM == "Noise_NK_25519_ChaChaPoly_SHA256"
    assert data["protocolVersion"] == E2EE_PROTOCOL_VERSION == 2
    assert len(public_key_from_b64(data["publicKeyB64"])) == 32


def test_a_handshake_gives_the_browser_a_session_whose_id_travels_encrypted(client: TestClient) -> None:
    handshake, hello = E2EEBrowser.begin(_server_public_key(client))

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
