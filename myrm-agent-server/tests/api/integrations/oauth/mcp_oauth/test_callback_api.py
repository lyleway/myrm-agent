"""Tests for GET /callback of the MCP OAuth authorization API.

Covers state validation, code exchange, token persistence and the browser result pages, including expired
state, provider errors and network failures.
"""

from __future__ import annotations

import html
import time
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from fastapi.testclient import TestClient
from myrm_agent_harness.toolkits.mcp.connection_manager import MCPConnectionManager

API_PREFIX = "/api/v1/integrations/mcp/oauth"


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
