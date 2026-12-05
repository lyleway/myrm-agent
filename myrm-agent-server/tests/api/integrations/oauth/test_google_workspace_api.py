"""Tests for Google Workspace OAuth authorization API."""

from __future__ import annotations

import asyncio
import html
import json
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.integrations.oauth.google_workspace import (
    _pending_auth,
    _successful_auth,
    _successful_auth_meta,
    check_google_workspace_oauth_state_status,
    handle_google_workspace_oauth_callback,
)
from app.services.agent.oauth_refresher import GOOGLE_WORKSPACE_ISSUER
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="integrations")
API_PREFIX = "/api/v1/integrations/google-workspace/oauth"


def _register_attempt(state: str = "s") -> str:
    _pending_auth[state] = {"code_verifier": "v" * 43, "redirect_uri": "http://localhost/cb", "created_at": str(time.time())}
    return state


def _token_response(body: dict[str, object] | None = None, *, status: int = 200) -> MagicMock:
    """An answer of the token endpoint; ``None`` makes its body unreadable as JSON."""
    response = MagicMock(status_code=status, text="invalid_grant")
    if body is None:
        response.json.side_effect = ValueError("not JSON")
    else:
        response.json.return_value = body
    return response


@contextmanager
def _token_endpoint(post: Callable[..., Awaitable[MagicMock]], *, skill: AsyncMock | None = None) -> Iterator[AsyncMock]:
    """Run the code exchange against *post* as the token endpoint, with a fake userinfo lookup and credential store.

    *skill* stands in for enabling the Google Workspace skill (by default it enables it). Yields the credential
    upsert the exchange saves to.
    """
    userinfo = MagicMock(status_code=200)
    userinfo.json.return_value = {"email": "user@example.com"}
    client = AsyncMock()
    client.post = AsyncMock(side_effect=post)
    client.get = AsyncMock(return_value=userinfo)
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)
    upsert = AsyncMock()
    with (
        patch("app.api.integrations.oauth.google_workspace.httpx.AsyncClient", return_value=client),
        patch("app.api.integrations.oauth.google_workspace.upsert_oauth_credential", upsert),
        patch(
            "app.api.integrations.oauth.google_workspace._maybe_enable_google_workspace_skill",
            skill if skill is not None else AsyncMock(return_value=(True, False)),
        ),
    ):
        yield upsert


async def _status_of(state: str) -> str:
    status = json.loads(bytes((await check_google_workspace_oauth_state_status(state)).body))["data"]["status"]
    assert isinstance(status, str)
    return status


@pytest.fixture
def client() -> Iterator[TestClient]:
    with patch(
        "app.core.security.auth.identity.is_loopback_ip",
        return_value=True,
    ):
        yield TestClient(app)


@pytest.fixture(autouse=True)
def _clean_oauth_state() -> Iterator[None]:
    _pending_auth.clear()
    _successful_auth.clear()
    _successful_auth_meta.clear()
    yield
    _pending_auth.clear()
    _successful_auth.clear()
    _successful_auth_meta.clear()


@pytest.fixture
def google_oauth_configured() -> Iterator[None]:
    with (
        patch("app.api.integrations.oauth.google_workspace_flow.settings.google_client_id", "test-client-id"),
        patch(
            "app.api.integrations.oauth.google_workspace_flow.settings.google_client_secret",
            SecretStr("test-client-secret"),
        ),
    ):
        yield


class TestGoogleWorkspaceOAuthConfig:
    def test_config_reports_not_configured(self, client: TestClient) -> None:
        with (
            patch("app.api.integrations.oauth.google_workspace_flow.settings.google_client_id", ""),
            patch(
                "app.api.integrations.oauth.google_workspace_flow.settings.google_client_secret",
                SecretStr(""),
            ),
        ):
            resp = client.get(f"{API_PREFIX}/config")
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["configured"] is False
        assert data["issuer"] == GOOGLE_WORKSPACE_ISSUER

    def test_config_reports_configured(self, client: TestClient, google_oauth_configured: None) -> None:
        resp = client.get(f"{API_PREFIX}/config")
        assert resp.status_code == 200
        assert resp.json()["data"]["configured"] is True


class TestGoogleWorkspaceOAuthStart:
    def test_start_requires_server_config(self, client: TestClient) -> None:
        with (
            patch("app.api.integrations.oauth.google_workspace_flow.settings.google_client_id", ""),
            patch(
                "app.api.integrations.oauth.google_workspace_flow.settings.google_client_secret",
                SecretStr(""),
            ),
        ):
            resp = client.post(f"{API_PREFIX}/start")
        assert resp.status_code == 503

    def test_start_returns_google_auth_url(self, client: TestClient, google_oauth_configured: None) -> None:
        resp = client.post(f"{API_PREFIX}/start")
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert "authorization_url" in data
        assert "state" in data

        parsed = urlparse(data["authorization_url"])
        assert parsed.netloc == "accounts.google.com"
        params = parse_qs(parsed.query)
        assert params["client_id"] == ["test-client-id"]
        assert params["access_type"] == ["offline"]
        assert params["prompt"] == ["consent"]
        assert params["code_challenge_method"] == ["S256"]

    def test_start_write_tier_includes_write_scopes(self, client: TestClient, google_oauth_configured: None) -> None:
        resp = client.post(f"{API_PREFIX}/start", json={"tier": "write"})
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data.get("tier") == "write"

        parsed = urlparse(data["authorization_url"])
        params = parse_qs(parsed.query)
        scope = params["scope"][0]
        assert "https://www.googleapis.com/auth/gmail.send" in scope
        assert "https://www.googleapis.com/auth/calendar.events" in scope
        with patch(
            "app.api.integrations.oauth.google_workspace_flow.get_public_ingress_base_url",
            new=AsyncMock(return_value="https://tenant.example.com"),
        ):
            resp = client.post(f"{API_PREFIX}/start")
        assert resp.status_code == 200
        state = resp.json()["data"]["state"]
        assert _pending_auth[state]["redirect_uri"] == (
            "https://tenant.example.com/api/v1/integrations/google-workspace/oauth/callback"
        )


class TestGoogleWorkspaceOAuthCallback:
    def test_callback_persists_credentials(self, client: TestClient, google_oauth_configured: None) -> None:
        start = client.post(f"{API_PREFIX}/start").json()["data"]
        state = start["state"]
        pending = _pending_auth[state]
        code_verifier = pending["code_verifier"]

        token_response = _token_response(
            {"access_token": "access-123", "refresh_token": "refresh-456", "expires_in": 3600, "scope": "calendar.readonly"}
        )
        enable_mock = AsyncMock(return_value=(True, False))

        with _token_endpoint(AsyncMock(return_value=token_response), skill=enable_mock) as upsert_mock:
            resp = client.get(
                f"{API_PREFIX}/callback",
                params={"code": "auth-code", "state": state},
            )

        assert resp.status_code == 200
        assert "Authorization complete" in resp.text
        upsert_mock.assert_awaited_once()
        call_args = upsert_mock.await_args
        assert call_args is not None
        assert call_args.args[1] == GOOGLE_WORKSPACE_ISSUER
        saved = call_args.args[2]
        assert saved["token"] == "access-123"
        assert saved["refresh_token"] == "refresh-456"
        assert saved["token_url"] == "https://oauth2.googleapis.com/token"
        assert "client_secret" not in saved
        assert "client_id" not in saved
        assert saved["user_id"] == "user@example.com"
        assert code_verifier
        enable_mock.assert_awaited_once()

        status = client.get(f"{API_PREFIX}/status/{state}").json()["data"]
        assert status["status"] == "success"
        assert status["skill_auto_enabled"] is True
        assert status["skill_was_user_disabled"] is False
        assert state not in _pending_auth, "the attempt, with its code verifier, is released once its code is exchanged"

    def test_callback_skips_enable_when_user_disabled_skill(self, client: TestClient, google_oauth_configured: None) -> None:
        start = client.post(f"{API_PREFIX}/start").json()["data"]
        state = start["state"]
        token_response = _token_response({"access_token": "access-123", "refresh_token": "refresh-456", "expires_in": 3600})

        with _token_endpoint(AsyncMock(return_value=token_response), skill=AsyncMock(return_value=(False, True))):
            resp = client.get(
                f"{API_PREFIX}/callback",
                params={"code": "auth-code", "state": state},
            )
        assert resp.status_code == 200
        status = client.get(f"{API_PREFIX}/status/{state}").json()["data"]
        assert status["skill_auto_enabled"] is False
        assert status["skill_was_user_disabled"] is True

    def test_callback_succeeds_when_enabling_the_skill_fails(self, client: TestClient, google_oauth_configured: None) -> None:
        """The credentials are already saved by then, so the connection counts as made."""
        state = _register_attempt()
        skill = AsyncMock(side_effect=RuntimeError("skill store unavailable"))

        with _token_endpoint(AsyncMock(return_value=_token_response({"access_token": "access-123"})), skill=skill) as upsert:
            resp = client.get(f"{API_PREFIX}/callback", params={"code": "c", "state": state})

        assert resp.status_code == 200
        assert "Authorization complete" in resp.text
        upsert.assert_awaited_once()
        status = client.get(f"{API_PREFIX}/status/{state}").json()["data"]
        assert (status["status"], status["skill_auto_enabled"]) == ("success", False)

    async def test_status_reads_an_exchange_in_flight_as_pending(self, google_oauth_configured: None) -> None:
        state = _register_attempt()
        seen: list[str] = []

        async def token_endpoint(*_args: object, **_kwargs: object) -> MagicMock:
            seen.append(await _status_of(state))
            return _token_response({"access_token": "access-123"})

        with _token_endpoint(token_endpoint):
            page = await handle_google_workspace_oauth_callback(code="c", state=state, db=AsyncMock())

        assert page.status_code == 200
        assert seen == ["pending"], "polling must not take an exchange in flight for a failure"
        assert await _status_of(state) == "success"

    async def test_a_cancelled_callback_releases_its_attempt(self, google_oauth_configured: None) -> None:
        state = _register_attempt()
        at_endpoint = asyncio.Event()

        async def token_endpoint(*_args: object, **_kwargs: object) -> MagicMock:
            at_endpoint.set()
            await asyncio.sleep(3600)
            return _token_response({})

        with _token_endpoint(token_endpoint):
            callback = asyncio.create_task(handle_google_workspace_oauth_callback(code="c", state=state, db=AsyncMock()))
            await at_endpoint.wait()
            callback.cancel()
            with pytest.raises(asyncio.CancelledError):
                await callback

        assert state not in _pending_auth

    def test_a_replay_shows_success_and_exchanges_nothing(self, client: TestClient, google_oauth_configured: None) -> None:
        state = _register_attempt()
        post = AsyncMock(return_value=_token_response({"access_token": "access-123"}))

        with _token_endpoint(post) as upsert:
            pages = [client.get(f"{API_PREFIX}/callback", params={"code": "c", "state": state}) for _ in range(2)]

        assert [page.status_code for page in pages] == [200, 200]
        assert "Authorization complete" in pages[1].text
        post.assert_awaited_once()
        upsert.assert_awaited_once()

    async def test_concurrent_callbacks_of_one_attempt_exchange_the_code_once(self, google_oauth_configured: None) -> None:
        state = _register_attempt()

        async def token_endpoint(*_args: object, **_kwargs: object) -> MagicMock:
            await asyncio.sleep(0)  # the redirects already started reach the gate while this exchange is still running
            return _token_response({"access_token": "access-123"})

        post = AsyncMock(side_effect=token_endpoint)
        with _token_endpoint(post) as upsert:
            pages = await asyncio.gather(
                *(handle_google_workspace_oauth_callback(code="c", state=state, db=AsyncMock()) for _ in range(20))
            )

        assert all(page.status_code == 200 and "Authorization complete" in bytes(page.body).decode() for page in pages)
        post.assert_awaited_once()
        upsert.assert_awaited_once()


class TestGoogleWorkspaceOAuthStatus:
    def test_state_status_success_after_callback(self, client: TestClient, google_oauth_configured: None) -> None:
        start = client.post(f"{API_PREFIX}/start").json()["data"]
        state = start["state"]
        _successful_auth[state] = time.time()
        resp = client.get(f"{API_PREFIX}/status/{state}")
        assert resp.json()["data"]["status"] == "success"

    def test_callback_invalid_state_returns_400(self, client: TestClient, google_oauth_configured: None) -> None:
        resp = client.get(
            f"{API_PREFIX}/callback",
            params={"code": "auth-code", "state": "invalid-state"},
        )
        assert resp.status_code == 400
        assert "This authorization has expired" in resp.text

    def test_callback_provider_error_shows_its_words_escaped(self, client: TestClient, google_oauth_configured: None) -> None:
        """RFC 6749 4.1.2.1: a refusal carries error and state but no code, and it ends the attempt."""
        payload = '<img src=x onerror="alert(1)">'
        state = _register_attempt()
        resp = client.get(
            f"{API_PREFIX}/callback",
            params={"state": state, "error": "access_denied", "error_description": payload},
        )
        assert resp.status_code == 400
        assert "Authorization was not completed" in resp.text
        assert payload not in resp.text
        assert html.escape(payload) in resp.text
        assert client.get(f"{API_PREFIX}/status/{state}").json()["data"]["status"] == "expired_or_invalid"

    def test_callback_unknown_state_shows_nothing_from_the_query(self, client: TestClient, google_oauth_configured: None) -> None:
        resp = client.get(
            f"{API_PREFIX}/callback",
            params={"state": "never-issued", "error": "access_denied", "error_description": "Call 555-0100"},
        )
        assert resp.status_code == 400
        assert "This authorization has expired" in resp.text
        assert "555-0100" not in resp.text

    def test_callback_expired_state_returns_400(self, client: TestClient, google_oauth_configured: None) -> None:
        _pending_auth["old"] = {"code_verifier": "v", "redirect_uri": "http://localhost/cb", "created_at": str(time.time() - 700)}
        resp = client.get(f"{API_PREFIX}/callback", params={"code": "c", "state": "old"})
        assert resp.status_code == 400
        assert "This authorization has expired" in resp.text

    @pytest.mark.parametrize(
        ("token_status", "token_body"),
        [(400, {}), (200, {"expires_in": 3600}), (200, {"access_token": "t", "expires_in": "abc"}), (200, None)],
        ids=["provider-rejects-code", "no-access-token", "unreadable-expiry", "not-json"],
    )
    def test_callback_unfinished_exchange_shows_one_plain_page(
        self, client: TestClient, google_oauth_configured: None, token_status: int, token_body: dict[str, object] | None
    ) -> None:
        state = _register_attempt()

        with _token_endpoint(AsyncMock(return_value=_token_response(token_body, status=token_status))) as upsert:
            resp = client.get(f"{API_PREFIX}/callback", params={"code": "c", "state": state})

        assert resp.status_code == 400
        assert "Couldn't finish connecting" in resp.text
        assert "HTTP" not in resp.text
        assert "access_token" not in resp.text
        upsert.assert_not_awaited()
        assert client.get(f"{API_PREFIX}/status/{state}").json()["data"]["status"] == "expired_or_invalid"

    def test_callback_network_error_text_stays_off_the_page(self, client: TestClient, google_oauth_configured: None) -> None:
        state = _register_attempt()
        payload = "<script>alert(1)</script>"

        with _token_endpoint(AsyncMock(side_effect=httpx.ConnectError(payload))):
            resp = client.get(f"{API_PREFIX}/callback", params={"code": "c", "state": state})

        assert resp.status_code == 500
        assert "Couldn't reach the service" in resp.text
        assert payload not in resp.text
        assert html.escape(payload) not in resp.text

    def test_connection_status_not_connected(self, client: TestClient) -> None:
        with patch(
            "app.api.integrations.oauth.google_workspace.load_oauth_credentials_row",
            new=AsyncMock(return_value=None),
        ):
            resp = client.get(f"{API_PREFIX}/status")
        assert resp.status_code == 200
        assert resp.json()["data"]["connected"] is False
