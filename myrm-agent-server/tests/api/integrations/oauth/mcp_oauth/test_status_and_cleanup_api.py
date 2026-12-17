"""Tests for GET /status and DELETE /{server_name} of the MCP OAuth authorization API, and for the lazy
garbage collection of expired pending and completed authorizations (_evict_expired_pending)."""

from __future__ import annotations

import time
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from myrm_agent_harness.toolkits.mcp.connection_manager import MCPConnectionManager

API_PREFIX = "/api/v1/integrations/mcp/oauth"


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
        statuses: dict[str, dict[str, object]] = resp.json()["data"]
        return statuses

    def test_status_returns_empty_when_no_tokens(self, client: TestClient) -> None:
        assert self._get_status(client, {}, None) == {}

    def test_status_returns_the_stored_token_state_when_no_pool_exists(self, client: TestClient) -> None:
        stored: dict[str, dict[str, object]] = {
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
        stored: dict[str, dict[str, object]] = {"mcp-1": {"connected": True, "reauth_required": False, "scope": None}}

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
    """Lazy garbage collection of expired pending and completed auth entries."""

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

    def test_gc_evicts_expired_completed_attempts_and_keeps_fresh_ones(self) -> None:
        from app.api.integrations.oauth.mcp import (
            _MAX_PENDING,
            _evict_expired_pending,
            _successful_auth,
        )

        now = time.time()
        _successful_auth.update({f"old-state-{i}": now - 700 for i in range(_MAX_PENDING)})
        _successful_auth["fresh-state"] = now

        _evict_expired_pending()

        assert list(_successful_auth) == ["fresh-state"]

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
