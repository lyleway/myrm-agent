"""The MCP OAuth authorization flow over real HTTP, from the Authorize button to the page the browser lands on.

The routes, the code exchange (``httpx`` to a token endpoint), the encrypted token rows in the test database and the
result pages are the product's own. The provider is a server on loopback (``LoopbackOAuthProvider``) that redirects the
browser the way a real one does and redeems a code only for the PKCE verifier of its challenge, so a regression in the
handshake ends the flow on the failed page instead of passing.
"""

from __future__ import annotations

import html
import socket
from collections.abc import AsyncIterator
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from tests.support.minimal_app import build_minimal_app
from tests.support.oauth_provider_standin import LoopbackOAuthProvider

pytestmark = pytest.mark.integration

app = build_minimal_app(preset="integrations")
API_PREFIX = "/api/v1/integrations/mcp/oauth"
REDIRECT_URI = f"http://test{API_PREFIX}/callback"
CLIENT_ID = "flow-client"
SERVER = "flow-mcp"


@pytest.fixture
async def backend() -> AsyncIterator[AsyncClient]:
    """The app over ASGI; the server's token row is removed afterwards so the shared test database keeps none."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client
        await client.delete(f"{API_PREFIX}/{SERVER}")


def _unanswered_endpoint() -> str:
    """A token endpoint nobody listens on: the port was free a moment ago."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{probe.getsockname()[1]}/token"


async def _authorize(
    backend: AsyncClient, provider: LoopbackOAuthProvider, *, token_endpoint: str | None = None
) -> tuple[str, str]:
    """Start an attempt as the Authorize button does and send the browser to the provider.

    Returns the attempt's state and the callback (path and query) the provider redirected the browser to.
    """
    started = await backend.post(
        f"{API_PREFIX}/start",
        json={
            "server_name": SERVER,
            "server_url": "https://mcp.example.com/mcp",
            "authorization_endpoint": provider.authorization_endpoint,
            "token_endpoint": token_endpoint or provider.token_endpoint,
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
        },
    )
    assert started.status_code == 200, started.text
    attempt = started.json()["data"]
    async with httpx.AsyncClient() as browser:
        redirected = await browser.get(attempt["authorization_url"])
    assert redirected.status_code == 302, redirected.text
    target = urlsplit(redirected.headers["location"])
    return attempt["state"], f"{target.path}?{target.query}"


async def _status_of(backend: AsyncClient, state: str) -> str:
    status = (await backend.get(f"{API_PREFIX}/status/{state}")).json()["data"]["status"]
    assert isinstance(status, str)
    return status


async def _connected(backend: AsyncClient) -> bool:
    return SERVER in (await backend.get(f"{API_PREFIX}/status")).json()["data"]


async def test_a_granted_authorization_is_exchanged_once_and_connects_the_server(backend: AsyncClient) -> None:
    with LoopbackOAuthProvider() as provider:
        state, callback = await _authorize(backend, provider)
        assert await _status_of(backend, state) == "pending"

        landed = await backend.get(callback)
        refreshed = await backend.get(callback)  # the browser refreshes the result page

    for page in (landed, refreshed):
        assert page.status_code == 200 and "Authorization complete" in page.text
    assert await _status_of(backend, state) == "success"
    assert await _connected(backend)
    # The provider redeems a code once, and only with the verifier, client and redirect URI of the request it was issued
    # for, so a second exchange or a mismatch would have ended on the failed page; one token request is all it saw.
    [form] = provider.token_requests
    assert form["grant_type"] == "authorization_code"
    assert form["code"] == parse_qs(urlsplit(callback).query)["code"][0]

    await backend.delete(f"{API_PREFIX}/{SERVER}")
    assert not await _connected(backend)


async def test_a_refused_authorization_ends_the_attempt_and_shows_the_explanation_as_text(backend: AsyncClient) -> None:
    explanation = '<img src=x onerror="steal()"> the user said no'
    with LoopbackOAuthProvider(decision="deny", explanation=explanation) as provider:
        state, callback = await _authorize(backend, provider)

        landed = await backend.get(callback)

    assert landed.status_code == 400 and "Authorization was not completed" in landed.text
    assert html.escape(explanation) in landed.text and explanation not in landed.text
    assert provider.token_requests == []
    assert await _status_of(backend, state) == "expired_or_invalid"
    assert not await _connected(backend)


async def test_a_code_the_provider_rejects_ends_the_attempt_on_the_failed_page(backend: AsyncClient) -> None:
    with LoopbackOAuthProvider() as provider:
        state, _issued_callback = await _authorize(backend, provider)

        landed = await backend.get(f"{API_PREFIX}/callback?{urlencode({'code': 'nobody-issued-this', 'state': state})}")

    assert landed.status_code == 400 and "Couldn't finish connecting" in landed.text
    assert [form["code"] for form in provider.token_requests] == ["nobody-issued-this"]
    assert await _status_of(backend, state) == "expired_or_invalid"
    assert not await _connected(backend)


async def test_a_token_endpoint_nobody_answers_ends_the_attempt_on_the_unreachable_page(backend: AsyncClient) -> None:
    with LoopbackOAuthProvider() as provider:
        state, callback = await _authorize(backend, provider, token_endpoint=_unanswered_endpoint())

        landed = await backend.get(callback)

    assert landed.status_code == 500 and "Couldn't reach the service" in landed.text
    assert provider.token_requests == []
    assert await _status_of(backend, state) == "expired_or_invalid"
    assert not await _connected(backend)
