"""The Google Workspace OAuth flow over real HTTP, from the Connect button to the credentials in the database.

The routes, the code exchange and the userinfo lookup (``httpx`` to the provider), the encrypted credential row in the
test database and the result pages are the product's own. Google's three endpoints are replaced by a server on
loopback (``LoopbackOAuthProvider``) that redirects the browser the way Google does and redeems a code only for the
PKCE verifier of its challenge, so a regression in the handshake ends the flow on the failed page instead of passing.
The two hooks that switch other features on once Google is connected are replaced: they write the skill and wiki
settings, which belong to their own tests.
"""

from __future__ import annotations

import html
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.api.integrations.oauth import google_workspace_flow as flow
from app.config.settings import settings
from app.database.connection import get_session
from app.services.agent.oauth_refresher import GOOGLE_WORKSPACE_ISSUER
from app.services.integrations.oauth_store import decrypt_oauth_credentials, load_oauth_credentials_row
from tests.api.integrations.oauth.google_workspace_testkit import API_PREFIX
from tests.support.minimal_app import build_minimal_app
from tests.support.oauth_provider_standin import (
    ACCESS_TOKEN,
    REFRESH_TOKEN,
    USER_EMAIL,
    LoopbackOAuthProvider,
    unanswered_endpoint,
)

pytestmark = pytest.mark.integration

app = build_minimal_app(preset="integrations")
CLIENT_ID = "flow-google-client"
CLIENT_SECRET = "flow-google-secret"


@pytest.fixture
async def backend() -> AsyncIterator[AsyncClient]:
    """The app over ASGI with empty attempt tables; the credential row is removed afterwards so the test database keeps none."""
    for table in (flow.pending_auth, flow.successful_auth, flow.successful_auth_meta):
        table.clear()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client
        await client.delete(API_PREFIX)
    for table in (flow.pending_auth, flow.successful_auth, flow.successful_auth_meta):
        table.clear()


@contextmanager
def _google_at(provider: LoopbackOAuthProvider, *, token_endpoint: str | None = None) -> Iterator[None]:
    """Run the flow with *provider* in the place of Google's authorization, token and userinfo endpoints."""
    with (
        patch.object(settings, "google_client_id", CLIENT_ID),
        patch.object(settings, "google_client_secret", SecretStr(CLIENT_SECRET)),
        patch.object(flow, "GOOGLE_AUTH_ENDPOINT", provider.authorization_endpoint),
        patch.object(flow, "GOOGLE_TOKEN_ENDPOINT", token_endpoint or provider.token_endpoint),
        patch.object(flow, "GOOGLE_USERINFO_ENDPOINT", provider.userinfo_endpoint),
        patch(
            "app.api.integrations.oauth.google_workspace._maybe_enable_google_workspace_skill",
            AsyncMock(return_value=(True, False)),
        ),
        patch("app.services.wiki.source_sync.defaults.maybe_enable_wiki_gmail_on_google_connect", AsyncMock(return_value=False)),
    ):
        yield


async def _authorize(backend: AsyncClient, *, tier: str = "readonly") -> tuple[str, str]:
    """Start an attempt as the Connect button does and send the browser to the provider.

    Returns the attempt's state and the callback (path and query) the provider redirected the browser to.
    """
    started = await backend.post(f"{API_PREFIX}/start", json={"tier": tier})
    assert started.status_code == 200, started.text
    attempt = started.json()["data"]
    async with httpx.AsyncClient() as browser:
        redirected = await browser.get(attempt["authorization_url"])
    assert redirected.status_code == 302, redirected.text
    target = urlsplit(redirected.headers["location"])
    return attempt["state"], f"{target.path}?{target.query}"


async def _state_status(backend: AsyncClient, state: str) -> dict[str, object]:
    status = (await backend.get(f"{API_PREFIX}/status/{state}")).json()["data"]
    assert isinstance(status, dict)
    return status


async def _connected(backend: AsyncClient) -> bool:
    return (await backend.get(f"{API_PREFIX}/status")).json()["data"]["connected"] is True


async def _stored_credential() -> dict[str, object]:
    """The credential of Google as the database holds it, decrypted."""
    async with get_session() as db:
        row = await load_oauth_credentials_row(db)
        assert row is not None, "no credential row was stored"
        credential = decrypt_oauth_credentials(row.config_value, row.is_encrypted)[GOOGLE_WORKSPACE_ISSUER]
    assert isinstance(credential, dict)
    return credential


async def test_a_granted_authorization_stores_the_credential_and_connects_google(backend: AsyncClient) -> None:
    with LoopbackOAuthProvider() as provider, _google_at(provider):
        state, callback = await _authorize(backend)
        assert await _state_status(backend, state) == {"status": "pending"}

        landed = await backend.get(callback)
        refreshed = await backend.get(callback)  # the browser refreshes the result page
        connection = (await backend.get(f"{API_PREFIX}/status")).json()["data"]

    for page in (landed, refreshed):
        assert page.status_code == 200 and "Authorization complete" in page.text
        assert page.headers["cache-control"] == "no-store" and "default-src 'none'" in page.headers["content-security-policy"]
    assert await _state_status(backend, state) == {
        "status": "success",
        "skill_auto_enabled": True,
        "skill_was_user_disabled": False,
    }
    assert connection["connected"] is True and connection["user_id"] == USER_EMAIL and connection["write_enabled"] is False

    [authorization] = provider.authorization_requests
    assert authorization["client_id"] == CLIENT_ID
    assert authorization["access_type"] == "offline" and authorization["prompt"] == "consent"
    assert set(authorization["scope"].split()) == set(flow.GOOGLE_WORKSPACE_SCOPES.split())
    # The provider redeems a code once, and only with the verifier, client and redirect URI of the request it was issued
    # for, so a second exchange or a mismatch would have ended on the failed page; one token request is all it saw.
    [form] = provider.token_requests
    assert form["code"] == parse_qs(urlsplit(callback).query)["code"][0]
    assert form["client_id"] == CLIENT_ID and form["client_secret"] == CLIENT_SECRET
    assert provider.userinfo_requests == [f"Bearer {ACCESS_TOKEN}"]

    credential = await _stored_credential()
    assert credential["token"] == ACCESS_TOKEN and credential["refresh_token"] == REFRESH_TOKEN
    assert credential["user_id"] == USER_EMAIL and credential["token_url"] == provider.token_endpoint

    assert (await backend.delete(API_PREFIX)).status_code == 200
    assert not await _connected(backend)


async def test_a_write_authorization_asks_for_the_write_scopes_and_reads_as_write_enabled(backend: AsyncClient) -> None:
    with LoopbackOAuthProvider() as provider, _google_at(provider):
        _state, callback = await _authorize(backend, tier="write")
        await backend.get(callback)
        connection = (await backend.get(f"{API_PREFIX}/status")).json()["data"]

    [authorization] = provider.authorization_requests
    assert set(flow.GOOGLE_WORKSPACE_WRITE_SCOPES) <= set(authorization["scope"].split())
    assert connection["connected"] is True and connection["write_enabled"] is True


async def test_a_refused_authorization_ends_the_attempt_and_shows_the_explanation_as_text(backend: AsyncClient) -> None:
    explanation = '<img src=x onerror="steal()"> the user said no'
    with LoopbackOAuthProvider(decision="deny", explanation=explanation) as provider, _google_at(provider):
        state, callback = await _authorize(backend)

        landed = await backend.get(callback)

    assert landed.status_code == 400 and "Authorization was not completed" in landed.text
    assert html.escape(explanation) in landed.text and explanation not in landed.text
    assert provider.token_requests == []
    assert await _state_status(backend, state) == {"status": "expired_or_invalid"}
    assert not await _connected(backend)


async def test_a_code_the_provider_rejects_ends_the_attempt_on_the_failed_page(backend: AsyncClient) -> None:
    with LoopbackOAuthProvider() as provider, _google_at(provider):
        state, _issued_callback = await _authorize(backend)

        landed = await backend.get(f"{API_PREFIX}/callback?{urlencode({'code': 'nobody-issued-this', 'state': state})}")

    assert landed.status_code == 400 and "Couldn't finish connecting" in landed.text
    assert [form["code"] for form in provider.token_requests] == ["nobody-issued-this"]
    assert await _state_status(backend, state) == {"status": "expired_or_invalid"}
    assert not await _connected(backend)


async def test_a_token_endpoint_nobody_answers_ends_the_attempt_on_the_unreachable_page(backend: AsyncClient) -> None:
    with LoopbackOAuthProvider() as provider, _google_at(provider, token_endpoint=unanswered_endpoint()):
        state, callback = await _authorize(backend)

        landed = await backend.get(callback)

    assert landed.status_code == 500 and "Couldn't reach the service" in landed.text
    assert provider.token_requests == []
    assert await _state_status(backend, state) == {"status": "expired_or_invalid"}
    assert not await _connected(backend)
