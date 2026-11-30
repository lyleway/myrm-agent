"""Tests for the MCP OAuth token store.

An in-flight token refresh must not resurrect a server that was disconnected while its refresh HTTP request was still
running; a token endpoint that is merely unavailable must cost the user nothing and be left alone for a while, whereas
one that rejects the refresh token must be reported as a rejection; and the provider acts on that against the real
store.
"""

from __future__ import annotations

import asyncio
import json
import time
from unittest.mock import MagicMock, patch

import httpx
import pytest
from myrm_agent_harness.toolkits.mcp.oauth import (
    MCPOAuthConfig,
    MCPOAuthProvider,
    MCPOAuthRefreshFailure,
    MCPOAuthToken,
)
from sqlalchemy import delete, select

from app.database.connection import get_session
from app.database.models import UserConfig
from app.services.agent.backends import mcp_oauth_store
from app.services.config.encryption import get_encryption_service

CONFIG_KEY = "mcpOAuthTokens"
SERVER_NAME = "notion-test"


def _oauth_config() -> MCPOAuthConfig:
    return MCPOAuthConfig(
        authorization_endpoint="",
        token_endpoint="https://api.example.com/oauth/token",
        client_id="client-id",
        client_secret="client-secret",
    )


def _expired_token() -> MCPOAuthToken:
    return MCPOAuthToken(
        access_token="old-token",
        token_type="Bearer",
        refresh_token="refresh-token",
        expires_at=time.time() - 100,
        scope="read",
    )


@pytest.fixture
async def seeded_token():
    from app.services.agent.backends.mcp_oauth_store import (
        DatabaseMCPOAuthTokenStore,
    )

    store = DatabaseMCPOAuthTokenStore()
    async with get_session() as db:
        await db.execute(delete(UserConfig).where(UserConfig.config_key == CONFIG_KEY))
        await db.commit()

    await store.save_token_with_config(SERVER_NAME, _expired_token(), _oauth_config())

    yield store

    async with get_session() as db:
        await db.execute(delete(UserConfig).where(UserConfig.config_key == CONFIG_KEY))
        await db.commit()


def _decrypt_blob(row: UserConfig) -> dict[str, object]:
    service = get_encryption_service()
    val = row.config_value
    if row.is_encrypted:
        if isinstance(val, str):
            val = service.decrypt(val)
        elif isinstance(val, dict) and "_cipher" in val:
            val = service.decrypt(val["_cipher"])
    return val if isinstance(val, dict) else {}


@pytest.mark.asyncio
async def test_refresh_discards_when_server_disconnected(seeded_token) -> None:
    """A disconnect during an in-flight MCP refresh must not resurrect the server."""
    store = seeded_token
    config = _oauth_config()

    async def _post(*args, **kwargs):
        await asyncio.sleep(0.05)
        # User disconnects the server while the refresh HTTP request is in flight.
        await store.delete_token(SERVER_NAME)
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {
            "access_token": "fresh-token",
            "refresh_token": "refresh-token",
            "expires_in": 3600,
        }
        return resp

    with patch("httpx.AsyncClient.post", side_effect=_post):
        result = await store.refresh_token_exchange(SERVER_NAME, config, "refresh-token")

    assert isinstance(result, MCPOAuthRefreshFailure), "a disconnected server has no authorization left to refresh"
    assert result.kind == "terminal"
    async with get_session() as db:
        row = (await db.execute(select(UserConfig).where(UserConfig.config_key == CONFIG_KEY))).scalars().first()
        assert row is not None
        assert SERVER_NAME not in _decrypt_blob(row)


@pytest.mark.asyncio
async def test_refresh_persists_when_server_connected(seeded_token) -> None:
    """Normal refresh (no concurrent disconnect) still persists the new token."""
    store = seeded_token
    config = _oauth_config()

    async def _post(*args, **kwargs):
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {
            "access_token": "fresh-token",
            "refresh_token": "refresh-token",
            "expires_in": 3600,
        }
        return resp

    with patch("httpx.AsyncClient.post", side_effect=_post):
        result = await store.refresh_token_exchange(SERVER_NAME, config, "refresh-token")

    assert result is not None
    assert result.access_token == "fresh-token"
    async with get_session() as db:
        row = (await db.execute(select(UserConfig).where(UserConfig.config_key == CONFIG_KEY))).scalars().first()
        assert row is not None
        blob = _decrypt_blob(row)
        assert SERVER_NAME in blob
        assert blob[SERVER_NAME]["access_token"] == "fresh-token"


@pytest.mark.asyncio
async def test_status_needs_no_reauthorization_for_an_expired_token_that_can_be_refreshed(seeded_token) -> None:
    """An expired access token with a refresh token is renewed on use, so the user has nothing to do."""
    statuses = await seeded_token.get_all_statuses()

    assert statuses[SERVER_NAME] == {"connected": True, "reauth_required": False, "scope": "read"}


@pytest.mark.asyncio
async def test_status_needs_reauthorization_for_an_expired_token_that_cannot_be_refreshed(seeded_token) -> None:
    unrenewable = _expired_token().model_copy(update={"refresh_token": None})
    await seeded_token.save_token_with_config(SERVER_NAME, unrenewable, _oauth_config())

    statuses = await seeded_token.get_all_statuses()

    assert statuses[SERVER_NAME] == {"connected": True, "reauth_required": True, "scope": "read"}


@pytest.mark.asyncio
async def test_status_needs_no_reauthorization_for_a_token_that_is_still_valid(seeded_token) -> None:
    valid = _expired_token().model_copy(update={"refresh_token": None, "expires_at": time.time() + 3600})
    await seeded_token.save_token_with_config(SERVER_NAME, valid, _oauth_config())

    statuses = await seeded_token.get_all_statuses()

    assert statuses[SERVER_NAME] == {"connected": True, "reauth_required": False, "scope": "read"}


@pytest.mark.asyncio
async def test_status_needs_reauthorization_for_a_corrupt_token(seeded_token) -> None:
    # No public API can write a malformed entry; the store must still report it instead of failing the listing.
    await seeded_token._save_tokens({SERVER_NAME: {"scope": "read"}})

    statuses = await seeded_token.get_all_statuses()

    assert statuses[SERVER_NAME] == {"connected": False, "reauth_required": True, "scope": None}


def _reply(status_code: int, body: object = None) -> MagicMock:
    """A token endpoint response; a body of None is not JSON (a proxy's error page)."""
    response = MagicMock()
    response.status_code = status_code
    response.text = "" if body is None else json.dumps(body)
    if body is None:
        response.json.side_effect = ValueError("not JSON")
    else:
        response.json.return_value = body
    return response


_GRANT = {"access_token": "fresh-token", "refresh_token": "refresh-token", "expires_in": 3600}
_REJECTION = {"error": "invalid_grant"}


class _TokenEndpoint:
    """Stands in for the token endpoint: plays back its replies in order (an exception is raised) and counts requests."""

    def __init__(self, *replies: MagicMock | Exception, delay: float = 0.0) -> None:
        self._replies = list(replies)
        self._delay = delay
        self.requests = 0

    def patched(self):
        return patch("httpx.AsyncClient.post", side_effect=self._post)

    async def _post(self, *args: object, **kwargs: object) -> MagicMock:
        self.requests += 1
        await asyncio.sleep(self._delay)
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def _cooldown_elapses() -> None:
    mcp_oauth_store._retry_not_before[SERVER_NAME] = time.monotonic() - 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        pytest.param(_reply(503), id="outage"),
        pytest.param(_reply(429, {"error": "slow_down"}), id="rate-limited"),
        pytest.param(_reply(400), id="gateway-error-page-in-front-of-the-issuer"),
        pytest.param(_reply(400, {"error": "temporarily_unavailable"}), id="issuer-asks-to-retry"),
        pytest.param(_reply(200, {"token_type": "Bearer"}), id="grant-without-access-token"),
        pytest.param(httpx.ReadTimeout("no answer"), id="timeout"),
        pytest.param(httpx.ConnectError("unreachable"), id="network"),
    ],
)
async def test_a_token_endpoint_that_is_unavailable_is_a_transient_failure_and_the_token_stays(
    seeded_token, reply: MagicMock | Exception
) -> None:
    with _TokenEndpoint(reply).patched():
        result = await seeded_token.refresh_token_exchange(SERVER_NAME, _oauth_config(), "refresh-token")

    assert isinstance(result, MCPOAuthRefreshFailure)
    assert result.kind == "transient"
    stored = await seeded_token.get_token(SERVER_NAME)
    assert stored is not None
    assert stored.access_token == "old-token"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        pytest.param(_reply(400, _REJECTION), id="grant-rejected"),
        pytest.param(_reply(401, {"error": "invalid_client"}), id="client-rejected"),
    ],
)
async def test_a_refresh_token_the_issuer_rejects_is_a_terminal_failure_the_provider_decides_on(
    seeded_token, reply: MagicMock
) -> None:
    with _TokenEndpoint(reply).patched():
        result = await seeded_token.refresh_token_exchange(SERVER_NAME, _oauth_config(), "refresh-token")

    assert isinstance(result, MCPOAuthRefreshFailure)
    assert result.kind == "terminal"
    assert await seeded_token.get_token(SERVER_NAME) is not None, "deleting the token is the provider's decision"


@pytest.mark.asyncio
async def test_the_token_endpoint_is_left_alone_for_a_while_after_a_transient_failure(seeded_token) -> None:
    endpoint = _TokenEndpoint(_reply(503), _reply(200, _GRANT))
    with endpoint.patched():
        first = await seeded_token.refresh_token_exchange(SERVER_NAME, _oauth_config(), "refresh-token")
        second = await seeded_token.refresh_token_exchange(SERVER_NAME, _oauth_config(), "refresh-token")
        assert endpoint.requests == 1, "no request is made while the issuer is cooling down"

        _cooldown_elapses()
        third = await seeded_token.refresh_token_exchange(SERVER_NAME, _oauth_config(), "refresh-token")

    assert isinstance(first, MCPOAuthRefreshFailure)
    assert isinstance(second, MCPOAuthRefreshFailure)
    assert second.kind == "transient"
    assert isinstance(third, MCPOAuthToken)
    assert third.access_token == "fresh-token"
    assert SERVER_NAME not in mcp_oauth_store._retry_not_before, "a success ends the cooldown"


@pytest.mark.asyncio
async def test_callers_that_arrive_during_an_outage_share_one_request(seeded_token) -> None:
    endpoint = _TokenEndpoint(_reply(503), delay=0.05)
    with endpoint.patched():
        results = await asyncio.gather(
            *(seeded_token.refresh_token_exchange(SERVER_NAME, _oauth_config(), "refresh-token") for _ in range(5))
        )

    assert endpoint.requests == 1
    assert all(isinstance(result, MCPOAuthRefreshFailure) and result.kind == "transient" for result in results)


@pytest.mark.asyncio
async def test_authorizing_again_ends_the_cooldown(seeded_token) -> None:
    with _TokenEndpoint(_reply(503)).patched():
        await seeded_token.refresh_token_exchange(SERVER_NAME, _oauth_config(), "refresh-token")
    assert SERVER_NAME in mcp_oauth_store._retry_not_before

    await seeded_token.save_token_with_config(SERVER_NAME, _expired_token(), _oauth_config())

    assert SERVER_NAME not in mcp_oauth_store._retry_not_before


@pytest.mark.asyncio
async def test_disconnecting_ends_the_cooldown(seeded_token) -> None:
    with _TokenEndpoint(_reply(503)).patched():
        await seeded_token.refresh_token_exchange(SERVER_NAME, _oauth_config(), "refresh-token")

    await seeded_token.delete_token(SERVER_NAME)

    assert SERVER_NAME not in mcp_oauth_store._retry_not_before


def _provider(store) -> MCPOAuthProvider:
    return MCPOAuthProvider(server_name=SERVER_NAME, oauth_config=_oauth_config(), token_store=store)


@pytest.mark.asyncio
async def test_an_outage_of_the_token_endpoint_does_not_cost_the_user_their_authorization(seeded_token) -> None:
    endpoint = _TokenEndpoint(_reply(503), _reply(200, _GRANT))
    provider = _provider(seeded_token)

    with endpoint.patched():
        during_outage = await provider.get_auth_headers(SERVER_NAME, "https://mcp.example.com")
        still_cooling = await provider.get_auth_headers(SERVER_NAME, "https://mcp.example.com")
        assert endpoint.requests == 1
        assert await seeded_token.get_token(SERVER_NAME) is not None

        _cooldown_elapses()
        recovered = await provider.get_auth_headers(SERVER_NAME, "https://mcp.example.com")

    assert during_outage == still_cooling == {"Authorization": "Bearer old-token"}
    assert recovered == {"Authorization": "Bearer fresh-token"}


@pytest.mark.asyncio
async def test_a_rejected_refresh_token_ends_the_authorization(seeded_token) -> None:
    with _TokenEndpoint(_reply(400, _REJECTION)).patched():
        headers = await _provider(seeded_token).get_auth_headers(SERVER_NAME, "https://mcp.example.com")

    assert headers == {}
    assert await seeded_token.get_token(SERVER_NAME) is None


@pytest.mark.asyncio
async def test_a_token_stored_by_another_path_survives_the_rejection_of_the_one_it_replaced(seeded_token) -> None:
    class _RotatedMeanwhile(_TokenEndpoint):
        async def _post(self, *args: object, **kwargs: object) -> MagicMock:
            rotated = MCPOAuthToken(access_token="rotated-token", refresh_token="rotated", expires_at=time.time() + 3600)
            await seeded_token.save_token(SERVER_NAME, rotated)
            return await super()._post(*args, **kwargs)

    with _RotatedMeanwhile(_reply(400, _REJECTION)).patched():
        headers = await _provider(seeded_token).get_auth_headers(SERVER_NAME, "https://mcp.example.com")

    assert headers == {"Authorization": "Bearer rotated-token"}
    assert await seeded_token.get_token(SERVER_NAME) is not None
