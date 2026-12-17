"""Tests for GET /callback of the MCP OAuth authorization API.

Covers state validation, code exchange, token persistence and the browser result pages, including expired
state, provider errors and network failures, and the life of an attempt: a refusal ends it, polling reads an
exchange in flight as pending, every way the exchange can end releases it, a replay of a finished attempt shows
its success again, and concurrent redirects exchange the code once.
"""

from __future__ import annotations

import asyncio
import html
import json
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from myrm_agent_harness.toolkits.mcp.connection_manager import MCPConnectionManager

from app.api.integrations.oauth.mcp import (
    _pending_auth,
    _successful_auth,
    check_mcp_oauth_state_status,
    handle_mcp_oauth_callback,
)
from app.api.integrations.oauth.result_page import OAuthOutcome, oauth_result_response

if TYPE_CHECKING:
    from httpx2 import Response  # the response type starlette's TestClient returns

API_PREFIX = "/api/v1/integrations/mcp/oauth"


def _token_response(body: dict[str, object] | None = None, *, status: int = 200) -> MagicMock:
    """An answer of the token endpoint; ``None`` makes its body unreadable as JSON."""
    response = MagicMock(status_code=status, text="invalid_grant")
    if body is None:
        response.json.side_effect = ValueError("not JSON")
    else:
        response.json.return_value = body
    return response


@contextmanager
def _token_endpoint(post: Callable[..., Awaitable[MagicMock]]) -> Iterator[AsyncMock]:
    """Run the code exchange against *post* as the token endpoint; yields the token store the exchange saves to."""
    store = AsyncMock()
    client = AsyncMock()
    client.post = AsyncMock(side_effect=post)
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    with (
        patch("app.api.integrations.oauth.mcp.httpx.AsyncClient", return_value=client),
        patch("app.api.integrations.oauth.mcp.get_mcp_oauth_token_store", return_value=store),
    ):
        yield store


async def _status_of(state: str) -> str:
    status = json.loads(bytes((await check_mcp_oauth_state_status(state)).body))["data"]["status"]
    assert isinstance(status, str)
    return status


def _plain_page(outcome: OAuthOutcome) -> bytes:
    """The page for *outcome* with nothing of its own under it: status codes, provider answers and error text stay in the log."""
    return bytes(oauth_result_response(outcome).body)


class TestCallbackEndpoint:
    """GET /callback — exchange auth code for tokens (browser redirect)."""

    def _setup_pending(self, state: str = "test-state") -> str:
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
    ) -> Response:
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
        assert not _pending_auth, "the attempt, with its code verifier, is released once its code is exchanged"
        assert time.time() - _successful_auth["test-state"] < 60, "the success is kept for ten minutes from when it was recorded"

    @pytest.mark.parametrize(
        ("secret", "expected"), [("s3cret", "s3cret"), ("", None)], ids=["confidential-client", "public-client"]
    )
    def test_callback_presents_the_client_secret_only_for_a_confidential_client(
        self, client: TestClient, secret: str, expected: str | None
    ) -> None:
        """A client registered without a secret presents none to the token endpoint and stores none."""
        state = self._setup_pending()
        _pending_auth[state]["client_secret"] = secret
        post = AsyncMock(return_value=_token_response({"access_token": "access-xyz"}))

        with _token_endpoint(post) as store:
            resp = client.get(f"{API_PREFIX}/callback", params={"code": "auth-code-abc", "state": state})

        assert resp.status_code == 200
        assert post.await_args is not None
        assert post.await_args.kwargs["data"].get("client_secret") == expected
        assert store.save_token_with_config.await_args.args[2].client_secret == expected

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
        """RFC 6749 4.1.2.1: a refusal carries error and state but no code, and it ends the attempt."""
        state = self._setup_pending()
        resp = client.get(
            f"{API_PREFIX}/callback",
            params={"state": state, "error": "access_denied", "error_description": "User denied"},
        )
        assert resp.status_code == 400
        assert "Authorization was not completed" in resp.text
        assert "User denied" in resp.text
        assert client.get(f"{API_PREFIX}/status/{state}").json()["data"]["status"] == "expired_or_invalid"

    def test_callback_unknown_state_shows_nothing_from_the_query(self, client: TestClient) -> None:
        resp = client.get(
            f"{API_PREFIX}/callback",
            params={"state": "never-issued", "error": "access_denied", "error_description": "Call 555-0100"},
        )
        assert resp.status_code == 400
        assert "This authorization has expired" in resp.text
        assert "555-0100" not in resp.text

    def test_callback_error_text_is_escaped(self, client: TestClient) -> None:
        """The provider's error text arrives in the query string, so anyone can put markup there."""
        payload = '<img src=x onerror="alert(1)">'
        state = self._setup_pending()
        resp = client.get(
            f"{API_PREFIX}/callback",
            params={"state": state, "error": "access_denied", "error_description": payload},
        )
        assert resp.status_code == 400
        assert payload not in resp.text
        assert html.escape(payload) in resp.text

    def test_callback_network_error_text_goes_to_the_log_not_the_page(
        self, client: TestClient, caplog: pytest.LogCaptureFixture
    ) -> None:
        state = self._setup_pending()
        text = "<script>alert(1)</script>"

        with _token_endpoint(AsyncMock(side_effect=httpx.ConnectError(text))):
            resp = client.get(f"{API_PREFIX}/callback", params={"code": "c", "state": state})

        assert resp.status_code == 500
        assert resp.content == _plain_page(OAuthOutcome.UNREACHABLE)
        assert text in caplog.text

    def test_callback_caps_every_phase_of_the_token_request_at_fifteen_seconds(self, client: TestClient) -> None:
        """The gate's thirty-second wait for a repeated redirect assumes no phase of the token request outlasts this cap."""
        state = self._setup_pending()

        with patch("app.api.integrations.oauth.mcp.httpx.AsyncClient", side_effect=httpx.ConnectError("down")) as client_class:
            client.get(f"{API_PREFIX}/callback", params={"code": "c", "state": state})

        assert client_class.call_args.kwargs["timeout"] == 15.0

    @pytest.mark.parametrize(
        ("age_seconds", "status", "page"),
        [(590, 200, "Authorization complete"), (610, 400, "This authorization has expired")],
        ids=["inside-ten-minutes", "past-ten-minutes"],
    )
    def test_callback_attempt_lives_ten_minutes(self, client: TestClient, age_seconds: int, status: int, page: str) -> None:
        state = self._setup_pending()
        _pending_auth[state]["created_at"] = str(time.time() - age_seconds)

        with _token_endpoint(AsyncMock(return_value=_token_response({"access_token": "t"}))):
            resp = client.get(f"{API_PREFIX}/callback", params={"code": "c", "state": state})

        assert resp.status_code == status
        assert page in resp.text

    def test_callback_token_exchange_http_failure(self, client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
        state = self._setup_pending()

        with _token_endpoint(AsyncMock(return_value=_token_response({}, status=400))):
            resp = client.get(
                f"{API_PREFIX}/callback",
                params={"code": "bad-code", "state": state},
            )
        assert resp.status_code == 400
        assert resp.content == _plain_page(OAuthOutcome.FAILED)
        assert "invalid_grant" in caplog.text, "the token endpoint's answer is kept in the log"

        retry = client.get(f"{API_PREFIX}/callback", params={"code": "bad-code", "state": state})
        assert "This authorization has expired" in retry.text, "a failed exchange ends the attempt"

    @pytest.mark.parametrize(
        "token_body",
        [{}, {"access_token": "t", "expires_in": "abc"}, None],
        ids=["no-access-token", "unreadable-expiry", "not-json"],
    )
    def test_callback_unusable_token_response_fails_the_attempt(
        self, client: TestClient, caplog: pytest.LogCaptureFixture, token_body: dict[str, object] | None
    ) -> None:
        state = self._setup_pending()

        with _token_endpoint(AsyncMock(return_value=_token_response(token_body))) as store:
            resp = client.get(f"{API_PREFIX}/callback", params={"code": "c", "state": state})

        assert resp.status_code == 400
        assert resp.content == _plain_page(OAuthOutcome.FAILED)
        assert "MCP OAuth callback failed" in caplog.text
        store.save_token_with_config.assert_not_called()
        assert client.get(f"{API_PREFIX}/status/{state}").json()["data"]["status"] == "expired_or_invalid"

    def test_callback_fails_the_attempt_when_the_token_cannot_be_saved(
        self, client: TestClient, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The authorization is complete only once the token is stored, so a token that cannot be stored completes nothing."""
        state = self._setup_pending()

        with _token_endpoint(AsyncMock(return_value=_token_response({"access_token": "t"}))) as store:
            store.save_token_with_config.side_effect = RuntimeError("token store unavailable")
            resp = client.get(f"{API_PREFIX}/callback", params={"code": "c", "state": state})

        assert resp.status_code == 400
        assert resp.content == _plain_page(OAuthOutcome.FAILED)
        assert "token store unavailable" in caplog.text
        assert client.get(f"{API_PREFIX}/status/{state}").json()["data"]["status"] == "expired_or_invalid"

    async def test_status_reads_an_exchange_in_flight_as_pending(self) -> None:
        state = self._setup_pending()
        seen: list[str] = []

        async def token_endpoint(*_args: object, **_kwargs: object) -> MagicMock:
            seen.append(await _status_of(state))
            return _token_response({"access_token": "access-xyz"})

        with _token_endpoint(token_endpoint):
            page = await handle_mcp_oauth_callback(code="c", state=state)

        assert page.status_code == 200
        assert seen == ["pending"], "polling must not take an exchange in flight for a failure"
        assert await _status_of(state) == "success"

    async def test_a_cancelled_callback_releases_its_attempt(self) -> None:
        state = self._setup_pending()
        at_endpoint = asyncio.Event()

        async def token_endpoint(*_args: object, **_kwargs: object) -> MagicMock:
            at_endpoint.set()
            await asyncio.sleep(3600)
            return _token_response({})

        with _token_endpoint(token_endpoint):
            callback = asyncio.create_task(handle_mcp_oauth_callback(code="c", state=state))
            await at_endpoint.wait()
            callback.cancel()
            with pytest.raises(asyncio.CancelledError):
                await callback

        assert state not in _pending_auth

    def test_a_replay_shows_success_and_exchanges_nothing(self, client: TestClient) -> None:
        state = self._setup_pending()
        post = AsyncMock(return_value=_token_response({"access_token": "access-xyz"}))
        pool = MagicMock()

        with _token_endpoint(post) as store, patch.object(MCPConnectionManager, "peek_instance", return_value=pool):
            pages = [client.get(f"{API_PREFIX}/callback", params={"code": "c", "state": state}) for _ in range(2)]

        assert [page.status_code for page in pages] == [200, 200]
        assert "Authorization complete" in pages[1].text
        post.assert_awaited_once()
        store.save_token_with_config.assert_awaited_once()
        pool.refresh_server_auth.assert_called_once_with("my-mcp")

    async def test_concurrent_callbacks_of_one_attempt_exchange_the_code_once(self) -> None:
        state = self._setup_pending()

        async def token_endpoint(*_args: object, **_kwargs: object) -> MagicMock:
            await asyncio.sleep(0)  # the redirects already started reach the gate while this exchange is still running
            return _token_response({"access_token": "access-xyz"})

        post = AsyncMock(side_effect=token_endpoint)
        with _token_endpoint(post) as store:
            pages = await asyncio.gather(*(handle_mcp_oauth_callback(code="c", state=state) for _ in range(20)))

        assert all(page.status_code == 200 and "Authorization complete" in bytes(page.body).decode() for page in pages)
        post.assert_awaited_once()
        store.save_token_with_config.assert_awaited_once()
