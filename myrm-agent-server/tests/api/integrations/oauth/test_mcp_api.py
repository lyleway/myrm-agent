"""Tests for MCP OAuth authorization API endpoints.

Covers:
- POST /start — PKCE pair generation, state persistence, auth URL building
- GET /callback — State validation, code exchange, token persistence (browser redirect)
- GET /status — OAuth status retrieval for all MCP servers
- DELETE /{server_name} — Token deletion
- Edge cases: expired state, server name mismatch, network errors
- Pending auth garbage collection (_evict_expired_pending)
"""

from __future__ import annotations

import html
import time
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from myrm_agent_harness.toolkits.mcp.connection_manager import MCPConnectionManager

from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="integrations")
API_PREFIX = "/api/v1/integrations/mcp/oauth"


@pytest.fixture
def client() -> Iterator[TestClient]:
    """TestClient with auth bypassed."""
    with patch(
        "app.core.security.auth.identity.is_loopback_ip",
        return_value=True,
    ):
        yield TestClient(app)


@pytest.fixture(autouse=True)
def _clean_pending_auth() -> Iterator[None]:
    """Reset module-level _pending_auth state between tests."""
    from app.api.integrations.oauth.mcp import _pending_auth

    _pending_auth.clear()
    yield
    _pending_auth.clear()


def _start_body(**changes: str) -> dict[str, str]:
    """A valid /start request, with *changes* applied."""
    return {
        "server_name": "my-mcp",
        "server_url": "https://mcp.example.com/mcp",
        "authorization_endpoint": "https://auth.example.com/authorize",
        "token_endpoint": "https://auth.example.com/token",
        "client_id": "cid",
        "redirect_uri": "http://localhost:3000/auth/mcp-callback",
    } | changes


class TestStartEndpoint:
    """POST /start — start MCP OAuth authorization flow."""

    def test_start_returns_authorization_url(self, client: TestClient) -> None:
        resp = client.post(
            f"{API_PREFIX}/start",
            json={
                "server_name": "my-mcp",
                "server_url": "https://mcp.example.com/mcp",
                "authorization_endpoint": "https://auth.example.com/authorize",
                "token_endpoint": "https://auth.example.com/token",
                "client_id": "cid-123",
                "scope": "read write",
                "redirect_uri": "http://localhost:3000/auth/mcp-callback",
            },
        )
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert "authorization_url" in data
        assert "state" in data

        parsed = urlparse(data["authorization_url"])
        params = parse_qs(parsed.query)
        assert params["response_type"] == ["code"]
        assert params["client_id"] == ["cid-123"]
        assert params["code_challenge_method"] == ["S256"]
        assert params["scope"] == ["read write"]
        assert "code_challenge" in params
        assert params["state"] == [data["state"]]

    def test_start_persists_pending_state(self, client: TestClient) -> None:
        from app.api.integrations.oauth.mcp import _pending_auth

        resp = client.post(
            f"{API_PREFIX}/start",
            json={
                "server_name": "my-mcp",
                "server_url": "https://mcp.example.com/mcp",
                "authorization_endpoint": "https://auth.example.com/authorize",
                "token_endpoint": "https://auth.example.com/token",
                "client_id": "cid",
                "redirect_uri": "http://localhost:3000/auth/mcp-callback",
            },
        )
        state = resp.json()["data"]["state"]
        assert state in _pending_auth
        pending = _pending_auth[state]
        assert pending["server_name"] == "my-mcp"
        assert pending["server_origin"] == "https://mcp.example.com"
        assert pending["client_id"] == "cid"
        assert "code_verifier" in pending
        assert pending["token_endpoint"] == "https://auth.example.com/token"

    def test_start_without_scope(self, client: TestClient) -> None:
        resp = client.post(
            f"{API_PREFIX}/start",
            json={
                "server_name": "no-scope-mcp",
                "server_url": "https://mcp.example.com/mcp",
                "authorization_endpoint": "https://auth.example.com/authorize",
                "token_endpoint": "https://auth.example.com/token",
                "client_id": "cid",
                "redirect_uri": "http://localhost:3000/auth/mcp-callback",
            },
        )
        assert resp.status_code == 200
        params = parse_qs(urlparse(resp.json()["data"]["authorization_url"]).query)
        assert "scope" not in params

    def test_start_with_client_secret(self, client: TestClient) -> None:
        from app.api.integrations.oauth.mcp import _pending_auth

        resp = client.post(
            f"{API_PREFIX}/start",
            json={
                "server_name": "confidential-mcp",
                "server_url": "https://mcp.example.com/mcp",
                "authorization_endpoint": "https://auth.example.com/authorize",
                "token_endpoint": "https://auth.example.com/token",
                "client_id": "cid",
                "client_secret": "secret-xyz",
                "redirect_uri": "http://localhost:3000/auth/mcp-callback",
            },
        )
        state = resp.json()["data"]["state"]
        assert _pending_auth[state]["client_secret"] == "secret-xyz"

    @pytest.mark.parametrize(
        "server_url",
        ["HTTPS://MCP.Example.com:443/mcp?x=1", "https://user:pw@mcp.example.com/other"],
    )
    def test_start_binds_the_flow_to_the_normalised_origin_of_the_server(self, client: TestClient, server_url: str) -> None:
        from app.api.integrations.oauth.mcp import _pending_auth

        resp = client.post(f"{API_PREFIX}/start", json=_start_body(server_url=server_url))

        assert resp.status_code == 200
        assert _pending_auth[resp.json()["data"]["state"]]["server_origin"] == "https://mcp.example.com"

    @pytest.mark.parametrize("server_url", ["", "not a url", "stdio://server", "ftp://mcp.example.com", "/relative"])
    def test_start_refuses_an_address_that_is_no_http_url(self, client: TestClient, server_url: str) -> None:
        from app.api.integrations.oauth.mcp import _pending_auth

        resp = client.post(f"{API_PREFIX}/start", json=_start_body(server_url=server_url))

        assert resp.status_code == 422
        assert _pending_auth == {}, "no flow may start for a token that could not be bound to a server"

    @pytest.mark.parametrize(
        "redirect_uri",
        ["/api/v1/integrations/mcp/oauth/callback", "", "not a url", "myrm://oauth/callback", "ftp://127.0.0.1/cb"],
    )
    def test_start_refuses_a_redirect_uri_that_is_no_absolute_http_url(self, client: TestClient, redirect_uri: str) -> None:
        from app.api.integrations.oauth.mcp import _pending_auth

        resp = client.post(f"{API_PREFIX}/start", json=_start_body(redirect_uri=redirect_uri))

        assert resp.status_code == 422
        assert "redirect_uri" in resp.json()["detail"]
        assert _pending_auth == {}, "a provider cannot send the browser back to a relative address"

    def test_start_carries_the_callback_address_verbatim_to_the_provider_and_the_token_exchange(self, client: TestClient) -> None:
        from app.api.integrations.oauth.mcp import _pending_auth

        callback = "http://127.0.0.1:25808/api/v1/integrations/mcp/oauth/callback"
        resp = client.post(f"{API_PREFIX}/start", json=_start_body(redirect_uri=callback))

        assert resp.status_code == 200
        data = resp.json()["data"]
        assert parse_qs(urlparse(data["authorization_url"]).query)["redirect_uri"] == [callback]
        assert _pending_auth[data["state"]]["redirect_uri"] == callback

    def test_start_requires_the_server_address(self, client: TestClient) -> None:
        body = _start_body()
        del body["server_url"]

        assert client.post(f"{API_PREFIX}/start", json=body).status_code == 422


class TestCallbackEndpoint:
    """GET /callback — exchange auth code for tokens (browser redirect)."""

    def _setup_pending(self, state: str = "test-state") -> str:
        from app.api.integrations.oauth.mcp import _pending_auth

        _pending_auth[state] = {
            "server_name": "my-mcp",
            "server_origin": "https://mcp.example.com",
            "code_verifier": "test-verifier-12345",
            "token_endpoint": "https://auth.example.com/token",
            "client_id": "cid",
            "client_secret": "",
            "redirect_uri": "http://localhost:3000/auth/mcp-callback",
            "scope": "read",
            "created_at": str(time.time()),
        }
        return state

    def _complete_authorization(
        self, client: TestClient, store: AsyncMock, pool: MCPConnectionManager | MagicMock | None = None
    ) -> httpx.Response:
        """Run a successful code exchange whose token is saved to *store*, with *pool* as the process-wide pool."""
        state = self._setup_pending()

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "access_token": "access-xyz",
            "token_type": "Bearer",
            "refresh_token": "refresh-xyz",
            "expires_in": 3600,
            "scope": "read",
        }

        with (
            patch("app.api.integrations.oauth.mcp.httpx.AsyncClient") as mock_client_cls,
            patch("app.api.integrations.oauth.mcp.get_mcp_oauth_token_store", return_value=store),
            patch.object(MCPConnectionManager, "peek_instance", return_value=pool),
        ):
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=mock_resp)
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=False)
            mock_client_cls.return_value = mock_client

            return client.get(
                f"{API_PREFIX}/callback",
                params={"code": "auth-code-abc", "state": state},
            )

    def test_callback_exchanges_code_successfully(self, client: TestClient) -> None:
        mock_store = AsyncMock()
        mock_store.save_token_with_config = AsyncMock()

        resp = self._complete_authorization(client, mock_store)

        assert resp.status_code == 200
        assert "Authorization complete" in resp.text
        assert "window.close" in resp.text
        mock_store.save_token_with_config.assert_called_once()
        saved_token = mock_store.save_token_with_config.call_args.args[1]
        assert saved_token.server_origin == "https://mcp.example.com", "the token is bound to the server the flow started for"

    def test_callback_makes_the_pool_reconnect_the_server_after_the_token_is_saved(self, client: TestClient) -> None:
        order: list[str] = []
        mock_store = AsyncMock()
        mock_store.save_token_with_config = AsyncMock(side_effect=lambda *_: order.append("saved"))
        pool = MagicMock()
        pool.refresh_server_auth.side_effect = lambda name: order.append(f"reconnect:{name}")

        resp = self._complete_authorization(client, mock_store, pool)

        assert resp.status_code == 200
        assert order == ["saved", "reconnect:my-mcp"], "the reconnect reads the token, so it must follow the save"

    def test_callback_still_succeeds_when_the_pool_cannot_reconnect(self, client: TestClient) -> None:
        mock_store = AsyncMock()
        pool = MagicMock()
        pool.refresh_server_auth.side_effect = RuntimeError("pool is shutting down")

        resp = self._complete_authorization(client, mock_store, pool)

        assert resp.status_code == 200
        assert "Authorization complete" in resp.text

    def test_callback_invalid_state(self, client: TestClient) -> None:
        resp = client.get(
            f"{API_PREFIX}/callback",
            params={"code": "code", "state": "nonexistent-state"},
        )
        assert resp.status_code == 400
        assert "This authorization has expired" in resp.text

    def test_callback_error_param(self, client: TestClient) -> None:
        resp = client.get(
            f"{API_PREFIX}/callback",
            params={"code": "", "state": "s", "error": "access_denied", "error_description": "User denied"},
        )
        assert resp.status_code == 400
        assert "Authorization was not completed" in resp.text
        assert "User denied" in resp.text

    def test_callback_error_text_is_escaped(self, client: TestClient) -> None:
        """The provider's error text arrives in the query string, so anyone can put markup there."""
        payload = '<img src=x onerror="alert(1)">'
        resp = client.get(
            f"{API_PREFIX}/callback",
            params={"code": "c", "state": "s", "error": "access_denied", "error_description": payload},
        )
        assert resp.status_code == 400
        assert payload not in resp.text
        assert html.escape(payload) in resp.text

    def test_callback_network_error_text_stays_off_the_page(self, client: TestClient) -> None:
        state = self._setup_pending()
        payload = "<script>alert(1)</script>"

        with patch("app.api.integrations.oauth.mcp.httpx.AsyncClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(side_effect=httpx.ConnectError(payload))
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=False)
            mock_client_cls.return_value = mock_client

            resp = client.get(f"{API_PREFIX}/callback", params={"code": "c", "state": state})

        assert resp.status_code == 500
        assert "Couldn't reach the service" in resp.text
        assert payload not in resp.text
        assert html.escape(payload) not in resp.text

    def test_callback_expired_state(self, client: TestClient) -> None:
        from app.api.integrations.oauth.mcp import _pending_auth

        state = "expired-state"
        _pending_auth[state] = {
            "server_name": "my-mcp",
            "code_verifier": "v",
            "token_endpoint": "https://auth.example.com/token",
            "client_id": "cid",
            "client_secret": "",
            "redirect_uri": "http://localhost:3000/auth/mcp-callback",
            "scope": "",
            "created_at": str(time.time() - 700),  # 11+ minutes ago
        }
        resp = client.get(
            f"{API_PREFIX}/callback",
            params={"code": "code", "state": state},
        )
        assert resp.status_code == 400
        assert "This authorization has expired" in resp.text

    def test_callback_token_exchange_http_failure(self, client: TestClient) -> None:
        state = self._setup_pending()

        mock_resp = MagicMock()
        mock_resp.status_code = 400
        mock_resp.text = "invalid_grant"

        with patch("app.api.integrations.oauth.mcp.httpx.AsyncClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=mock_resp)
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=False)
            mock_client_cls.return_value = mock_client

            resp = client.get(
                f"{API_PREFIX}/callback",
                params={"code": "bad-code", "state": state},
            )
        assert resp.status_code == 400
        assert "Couldn't finish connecting" in resp.text
        assert "HTTP" not in resp.text


class TestStatusEndpoint:
    """GET /status — retrieve OAuth status for all servers."""

    @staticmethod
    def _get_status(
        client: TestClient, stored: dict[str, dict[str, object]], pool: MCPConnectionManager | None
    ) -> dict[str, dict[str, object]]:
        mock_store = AsyncMock()
        mock_store.get_all_statuses = AsyncMock(return_value=stored)
        with (
            patch("app.api.integrations.oauth.mcp.get_mcp_oauth_token_store", return_value=mock_store),
            patch.object(MCPConnectionManager, "peek_instance", return_value=pool),
        ):
            resp = client.get(f"{API_PREFIX}/status")
        assert resp.status_code == 200
        return resp.json()["data"]

    def test_status_returns_empty_when_no_tokens(self, client: TestClient) -> None:
        assert self._get_status(client, {}, None) == {}

    def test_status_returns_the_stored_token_state_when_no_pool_exists(self, client: TestClient) -> None:
        stored = {
            "mcp-1": {"connected": True, "reauth_required": False, "scope": "read"},
            "mcp-2": {"connected": True, "reauth_required": True, "scope": None},
        }

        assert self._get_status(client, stored, None) == stored

    def test_status_flags_servers_the_pool_saw_refuse_the_credentials(self, client: TestClient) -> None:
        pool = MCPConnectionManager()
        pool.auth_state_for("mcp-1").observe(401)
        pool.auth_state_for("mcp-2").observe(401)
        pool.auth_state_for("mcp-3").observe(200)
        stored = {"mcp-1": {"connected": True, "reauth_required": False, "scope": "read"}}

        data = self._get_status(client, stored, pool)

        assert data["mcp-1"] == {"connected": True, "reauth_required": True, "scope": "read"}
        # A server whose token was already dropped has no stored entry but still needs the user.
        assert data["mcp-2"] == {"connected": False, "reauth_required": True, "scope": None}
        assert "mcp-3" not in data

    def test_status_stops_flagging_a_server_once_it_accepted_the_credentials_again(self, client: TestClient) -> None:
        pool = MCPConnectionManager()
        pool.auth_state_for("mcp-1").observe(401)
        pool.auth_state_for("mcp-1").observe(200)
        stored = {"mcp-1": {"connected": True, "reauth_required": False, "scope": None}}

        assert self._get_status(client, stored, pool)["mcp-1"]["reauth_required"] is False


class TestDeleteEndpoint:
    """DELETE /{server_name} — disconnect MCP OAuth."""

    def test_delete_success(self, client: TestClient) -> None:
        mock_store = AsyncMock()
        mock_store.delete_token = AsyncMock()

        with patch("app.api.integrations.oauth.mcp.get_mcp_oauth_token_store", return_value=mock_store):
            resp = client.delete(f"{API_PREFIX}/my-mcp")

        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["server_name"] == "my-mcp"
        assert data["connected"] is False
        mock_store.delete_token.assert_called_once_with("my-mcp")


class TestPendingAuthGC:
    """Lazy garbage collection of expired pending auth entries."""

    def test_gc_evicts_expired_entries(self) -> None:
        from app.api.integrations.oauth.mcp import (
            _MAX_PENDING,
            _evict_expired_pending,
            _pending_auth,
        )

        _pending_auth.clear()
        now = time.time()
        for i in range(_MAX_PENDING + 5):
            _pending_auth[f"old-state-{i}"] = {
                "server_name": f"s{i}",
                "code_verifier": "v",
                "token_endpoint": "https://a.com/token",
                "client_id": "c",
                "client_secret": "",
                "redirect_uri": "http://localhost:3000/cb",
                "scope": "",
                "created_at": str(now - 700),
            }

        _evict_expired_pending()

        expired_keys = [k for k in _pending_auth if k.startswith("old-state-")]
        assert len(expired_keys) == 0

    def test_gc_does_not_evict_when_below_max(self) -> None:
        from app.api.integrations.oauth.mcp import (
            _evict_expired_pending,
            _pending_auth,
        )

        _pending_auth.clear()
        _pending_auth["keep-me"] = {
            "server_name": "s",
            "code_verifier": "v",
            "token_endpoint": "https://a.com/token",
            "client_id": "c",
            "client_secret": "",
            "redirect_uri": "http://localhost:3000/cb",
            "scope": "",
            "created_at": str(time.time() - 700),
        }

        _evict_expired_pending()

        assert "keep-me" in _pending_auth
