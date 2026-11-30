"""What the OAuth provider does with the user's authorization when the token endpoint does not hand out a token.

A refresh that fails because the issuer is down says nothing about the authorization, so the stored token must
survive it; only the issuer rejecting the refresh token ends the authorization. The store reports which of the two it
was; the provider acts on that, and on what the store holds by then.
"""

from __future__ import annotations

import time

from myrm_agent_harness.toolkits.mcp.oauth import (
    MCPOAuthConfig,
    MCPOAuthProvider,
    MCPOAuthRefreshFailure,
    MCPOAuthToken,
)
from tests.support.mcp_testkit.memory_token_store import MemoryTokenStore

_SERVER = "notion"
_URL = "https://mcp.example.com"
_STALE_HEADERS = {"Authorization": "Bearer expired-access"}

_TRANSIENT = MCPOAuthRefreshFailure("transient", "HTTP 503")
_REJECTED = MCPOAuthRefreshFailure("terminal", "invalid_grant")


def _expired(*, refresh_token: str | None = "refresh-1") -> MCPOAuthToken:
    return MCPOAuthToken(access_token="expired-access", refresh_token=refresh_token, expires_at=time.time() - 100)


def _fresh(access_token: str = "fresh-access") -> MCPOAuthToken:
    return MCPOAuthToken(access_token=access_token, refresh_token="refresh-2", expires_at=time.time() + 3600)


def _provider(store: MemoryTokenStore) -> MCPOAuthProvider:
    config = MCPOAuthConfig(
        authorization_endpoint="https://auth.example.com/authorize",
        token_endpoint="https://auth.example.com/token",
        client_id="cid",
    )
    return MCPOAuthProvider(server_name=_SERVER, oauth_config=config, token_store=store)


class TestATransientFailureKeepsTheAuthorization:
    async def test_the_stored_token_is_kept_and_still_presented(self) -> None:
        store = MemoryTokenStore(_expired(), [_TRANSIENT])

        headers = await _provider(store).get_auth_headers(_SERVER, _URL)

        assert headers == _STALE_HEADERS
        assert store.token is not None
        assert store.deletions == 0

    async def test_an_exchange_that_raises_is_not_a_rejection(self) -> None:
        store = MemoryTokenStore(_expired(), [RuntimeError("connection reset")])

        headers = await _provider(store).get_auth_headers(_SERVER, _URL)

        assert headers == _STALE_HEADERS
        assert store.token is not None
        assert store.deletions == 0

    async def test_the_next_call_recovers_without_the_user_doing_anything(self) -> None:
        store = MemoryTokenStore(_expired(), [_TRANSIENT, _fresh()])
        provider = _provider(store)

        assert await provider.get_auth_headers(_SERVER, _URL) == _STALE_HEADERS
        assert await provider.get_auth_headers(_SERVER, _URL) == {"Authorization": "Bearer fresh-access"}

        assert store.exchanges == 2
        assert store.deletions == 0


class TestARejectionEndsTheAuthorization:
    async def test_a_refresh_token_the_issuer_rejected_deletes_the_token(self) -> None:
        store = MemoryTokenStore(_expired(), [_REJECTED])

        headers = await _provider(store).get_auth_headers(_SERVER, _URL)

        assert headers == {}
        assert store.token is None
        assert store.deletions == 1

    async def test_an_expired_token_that_can_never_be_refreshed_is_deleted(self) -> None:
        store = MemoryTokenStore(_expired(refresh_token=None))

        headers = await _provider(store).get_auth_headers(_SERVER, _URL)

        assert headers == {}
        assert store.token is None
        assert store.exchanges == 0

    async def test_a_token_another_path_stored_in_the_meantime_is_kept_and_used(self) -> None:
        # The issuer rotated the refresh token for the other path, so it rejects ours.
        def rotated_elsewhere(store: MemoryTokenStore) -> None:
            store.token = _fresh("rotated-access")

        store = MemoryTokenStore(_expired(), [_REJECTED], during_exchange=rotated_elsewhere)

        headers = await _provider(store).get_auth_headers(_SERVER, _URL)

        assert headers == {"Authorization": "Bearer rotated-access"}
        assert store.deletions == 0

    async def test_a_rejection_after_the_user_disconnected_has_nothing_left_to_delete(self) -> None:
        def disconnected(store: MemoryTokenStore) -> None:
            store.token = None

        store = MemoryTokenStore(_expired(), [_REJECTED], during_exchange=disconnected)

        assert await _provider(store).get_auth_headers(_SERVER, _URL) == {}
        assert store.deletions == 0
