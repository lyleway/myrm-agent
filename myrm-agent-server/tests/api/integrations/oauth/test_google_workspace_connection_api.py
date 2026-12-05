"""Tests for the Google Workspace connection routes: ``GET /status`` reports the stored credential, ``DELETE`` removes it."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.services.agent.oauth_refresher import GOOGLE_WORKSPACE_ISSUER
from app.services.integrations.oauth_store import GOOGLE_WORKSPACE_WRITE_SCOPE_MARKERS
from tests.api.integrations.oauth.google_workspace_testkit import API_PREFIX
from tests.support.minimal_app import build_minimal_app

if TYPE_CHECKING:
    from httpx2 import Response  # the response type starlette's TestClient returns

app = build_minimal_app(preset="integrations")
ROUTES = "app.api.integrations.oauth.google_workspace"
READ_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
STORED_ROW = SimpleNamespace(config_value="stored", is_encrypted=True)
NOT_CONNECTED = {
    "issuer": GOOGLE_WORKSPACE_ISSUER,
    "connected": False,
    "write_enabled": False,
    "user_id": None,
    "scope": None,
    "expires_at": None,
}


@pytest.fixture
def client() -> Iterator[TestClient]:
    with patch("app.core.security.auth.identity.is_loopback_ip", return_value=True):
        yield TestClient(app)


def _get_status(
    client: TestClient, *, token_stored: bool, row: SimpleNamespace | None, credentials: dict[str, object]
) -> Response:
    """GET /status while the credential store answers *token_stored*, then *row* and, once that is decrypted, *credentials*."""
    with (
        patch(f"{ROUTES}.is_oauth_issuer_connected", new=AsyncMock(return_value=token_stored)),
        patch(f"{ROUTES}.load_oauth_credentials_row", new=AsyncMock(return_value=row)),
        patch(f"{ROUTES}.decrypt_oauth_credentials", return_value=credentials),
    ):
        return client.get(f"{API_PREFIX}/status")


class TestConnectionStatus:
    def test_no_stored_token_reads_as_not_connected(self, client: TestClient) -> None:
        resp = _get_status(client, token_stored=False, row=None, credentials={})

        assert resp.status_code == 200
        assert resp.json()["data"] == NOT_CONNECTED

    def test_a_stored_token_reads_as_connected_with_its_account_scope_and_expiry(self, client: TestClient) -> None:
        entry = {"token": "access-123", "user_id": "user@example.com", "scope": READ_SCOPE, "expires_at": 1_900_000_000.0}

        resp = _get_status(client, token_stored=True, row=STORED_ROW, credentials={GOOGLE_WORKSPACE_ISSUER: entry})

        assert resp.status_code == 200
        assert resp.json()["data"] == {
            "issuer": GOOGLE_WORKSPACE_ISSUER,
            "connected": True,
            "write_enabled": False,
            "user_id": "user@example.com",
            "scope": READ_SCOPE,
            "expires_at": 1_900_000_000.0,
        }

    @pytest.mark.parametrize(
        ("scope", "write_enabled"),
        [
            (" ".join((READ_SCOPE, *GOOGLE_WORKSPACE_WRITE_SCOPE_MARKERS)), True),
            (" ".join((READ_SCOPE, GOOGLE_WORKSPACE_WRITE_SCOPE_MARKERS[0])), False),
            (READ_SCOPE, False),
        ],
        ids=["every-write-scope", "one-write-scope-only", "read-only"],
    )
    def test_write_access_needs_every_write_scope(self, client: TestClient, scope: str, write_enabled: bool) -> None:
        entry = {"token": "access-123", "scope": scope}

        resp = _get_status(client, token_stored=True, row=STORED_ROW, credentials={GOOGLE_WORKSPACE_ISSUER: entry})

        assert resp.json()["data"]["write_enabled"] is write_enabled

    def test_a_token_removed_between_the_two_reads_reads_as_not_connected(self, client: TestClient) -> None:
        """The route reads the store twice; a disconnect landing in between must not report a connection."""
        resp = _get_status(client, token_stored=True, row=STORED_ROW, credentials={})

        assert resp.status_code == 200
        assert resp.json()["data"] == NOT_CONNECTED

    def test_a_credential_row_removed_between_the_two_reads_is_reported_as_inconsistent(self, client: TestClient) -> None:
        resp = _get_status(client, token_stored=True, row=None, credentials={})

        assert resp.status_code == 503


class TestDisconnect:
    def test_disconnect_removes_the_stored_credential(self, client: TestClient) -> None:
        with patch(f"{ROUTES}.delete_oauth_credential", new=AsyncMock(return_value=True)) as delete:
            resp = client.delete(API_PREFIX)

        assert resp.status_code == 200
        assert resp.json()["data"] == {"issuer": GOOGLE_WORKSPACE_ISSUER, "connected": False}
        delete.assert_awaited_once()
        assert delete.await_args is not None
        assert delete.await_args.args[1] == GOOGLE_WORKSPACE_ISSUER

    def test_disconnect_without_a_connection_is_a_404(self, client: TestClient) -> None:
        with patch(f"{ROUTES}.delete_oauth_credential", new=AsyncMock(return_value=False)):
            resp = client.delete(API_PREFIX)

        assert resp.status_code == 404
