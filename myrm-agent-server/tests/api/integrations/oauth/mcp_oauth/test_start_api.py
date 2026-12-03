"""Tests for POST /start of the MCP OAuth authorization API.

Covers PKCE pair generation, state persistence, authorization URL building and the validation of the
server address and the callback address the flow is bound to.
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

API_PREFIX = "/api/v1/integrations/mcp/oauth"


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
