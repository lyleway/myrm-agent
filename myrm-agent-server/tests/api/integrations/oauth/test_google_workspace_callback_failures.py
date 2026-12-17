"""The Google Workspace callback when an admitted redirect cannot complete the authorization: the page says nothing of
why, the attempt ends, and the log keeps the cause, which is the only place it is kept."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.integrations.oauth.result_page import OAuthOutcome
from tests.api.integrations.oauth.google_workspace_testkit import (
    API_PREFIX,
    google_token_endpoint,
    google_token_response,
    plain_page,
    register_attempt,
)


class TestGoogleWorkspaceCallbackFailures:
    @pytest.mark.parametrize(
        ("token_status", "token_body", "logged"),
        [
            (400, {}, "invalid_grant"),
            (200, {"expires_in": 3600}, "no access_token"),
            (200, {"access_token": "t", "expires_in": "abc"}, "Google OAuth callback failed"),
            (200, None, "Google OAuth callback failed"),
        ],
        ids=["provider-rejects-code", "no-access-token", "unreadable-expiry", "not-json"],
    )
    def test_an_unfinished_exchange_shows_one_plain_page_and_logs_why(
        self,
        client: TestClient,
        google_oauth_configured: None,
        caplog: pytest.LogCaptureFixture,
        token_status: int,
        token_body: dict[str, object] | None,
        logged: str,
    ) -> None:
        state = register_attempt()

        with google_token_endpoint(AsyncMock(return_value=google_token_response(token_body, status=token_status))) as upsert:
            resp = client.get(f"{API_PREFIX}/callback", params={"code": "c", "state": state})

        assert resp.status_code == 400
        assert resp.content == plain_page(OAuthOutcome.FAILED)
        assert logged in caplog.text
        upsert.assert_not_awaited()
        assert client.get(f"{API_PREFIX}/status/{state}").json()["data"]["status"] == "expired_or_invalid"

    def test_credentials_that_cannot_be_saved_complete_nothing(
        self, client: TestClient, google_oauth_configured: None, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The authorization is complete only once the credentials are stored."""
        state = register_attempt()

        with google_token_endpoint(AsyncMock(return_value=google_token_response({"access_token": "t"}))) as upsert:
            upsert.side_effect = RuntimeError("credential store unavailable")
            resp = client.get(f"{API_PREFIX}/callback", params={"code": "c", "state": state})

        assert resp.status_code == 400
        assert resp.content == plain_page(OAuthOutcome.FAILED)
        assert "credential store unavailable" in caplog.text
        assert client.get(f"{API_PREFIX}/status/{state}").json()["data"]["status"] == "expired_or_invalid"

    def test_a_network_error_shows_the_unreachable_page_and_logs_its_text(
        self, client: TestClient, google_oauth_configured: None, caplog: pytest.LogCaptureFixture
    ) -> None:
        state = register_attempt()
        text = "<script>alert(1)</script>"

        with google_token_endpoint(AsyncMock(side_effect=httpx.ConnectError(text))):
            resp = client.get(f"{API_PREFIX}/callback", params={"code": "c", "state": state})

        assert resp.status_code == 500
        assert resp.content == plain_page(OAuthOutcome.UNREACHABLE)
        assert text in caplog.text

    def test_every_phase_of_the_token_request_is_capped_at_fifteen_seconds(
        self, client: TestClient, google_oauth_configured: None
    ) -> None:
        """The gate's thirty-second wait for a repeated redirect assumes no phase of the token request outlasts this cap."""
        state = register_attempt()

        with patch(
            "app.api.integrations.oauth.google_workspace.httpx.AsyncClient", side_effect=httpx.ConnectError("down")
        ) as client_class:
            client.get(f"{API_PREFIX}/callback", params={"code": "c", "state": state})

        assert client_class.call_args.kwargs["timeout"] == 15.0
