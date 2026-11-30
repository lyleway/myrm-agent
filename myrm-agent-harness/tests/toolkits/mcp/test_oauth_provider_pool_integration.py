"""The user's OAuth authorization seen through the production pool: ended for good, or only out of reach for a while.

When the issuer rejects the refresh token the stored token is deleted and the pool connects without credentials; the
server's refusal is what makes the pool ask the user to authorize again. When the issuer is only unreachable the stored
token stays, and once the issuer answers again the same authorization works with no action from the user. Both run the
real provider and pool against a loopback server that refuses what it does not accept.
"""

from __future__ import annotations

import time
from unittest.mock import patch

import pytest

from myrm_agent_harness.toolkits.mcp.oauth import (
    MCPOAuthConfig,
    MCPOAuthProvider,
    MCPOAuthRefreshFailure,
    MCPOAuthToken,
)
from tests.support.mcp_testkit.gated_pool import GATED_SERVER_NAME, serve_gated
from tests.support.mcp_testkit.memory_token_store import MemoryTokenStore

_NOTIFY = "myrm_agent_harness.toolkits.mcp.auth_notify.notify_mcp_auth_expired"
_FRESH_HEADER = "Bearer fresh-access"


def _expired() -> MCPOAuthToken:
    return MCPOAuthToken(access_token="expired-access", refresh_token="refresh-1", expires_at=time.time() - 100)


def _fresh() -> MCPOAuthToken:
    return MCPOAuthToken(access_token="fresh-access", refresh_token="refresh-2", expires_at=time.time() + 3600)


def _provider(store: MemoryTokenStore) -> MCPOAuthProvider:
    config = MCPOAuthConfig(
        authorization_endpoint="https://auth.example.com/authorize",
        token_endpoint="https://auth.example.com/token",
        client_id="cid",
    )
    return MCPOAuthProvider(server_name=GATED_SERVER_NAME, oauth_config=config, token_store=store)


class TestTheIssuerRejectsTheRefreshToken:
    async def test_the_token_is_deleted_and_the_pool_asks_the_user_to_authorize_again(self) -> None:
        store = MemoryTokenStore(_expired(), [MCPOAuthRefreshFailure("terminal", "invalid_grant")])
        async with serve_gated("streamable_http", accepted={_FRESH_HEADER}, auth_provider=_provider(store)) as served:
            with patch(_NOTIFY) as notify, pytest.raises(RuntimeError, match="failed to start"):
                await served.manager.get_connection([served.config])

            assert store.token is None
            assert served.manager.needs_authorization(GATED_SERVER_NAME)
            notify.assert_called_once()
            assert set(served.gate.presented) == {None}, "nothing is presented once the authorization has ended"


class TestTheIssuerIsOnlyUnreachable:
    async def test_the_token_stays_and_the_same_authorization_works_once_the_issuer_answers(self) -> None:
        store = MemoryTokenStore(_expired(), repeat=MCPOAuthRefreshFailure("transient", "HTTP 503"))
        async with serve_gated("streamable_http", accepted={_FRESH_HEADER}, auth_provider=_provider(store)) as served:
            with patch(_NOTIFY), pytest.raises(RuntimeError, match="failed to start"):
                await served.manager.get_connection([served.config])

            assert store.token is not None, "an outage of the issuer must not cost the user their authorization"
            assert store.deletions == 0

            store.repeat = _fresh()
            served.manager.refresh_server_auth(GATED_SERVER_NAME)
            _, echo = await served.echo()

            assert "echo:back" in str(await echo.ainvoke({"text": "back"}))
            assert not served.manager.needs_authorization(GATED_SERVER_NAME)
            assert served.gate.presented[-1] == _FRESH_HEADER

    async def test_an_issuer_that_answers_again_while_the_session_connects_costs_the_user_nothing(self) -> None:
        store = MemoryTokenStore(_expired(), [MCPOAuthRefreshFailure("transient", "HTTP 503"), _fresh()])
        async with serve_gated("streamable_http", accepted={_FRESH_HEADER}, auth_provider=_provider(store)) as served:
            with patch(_NOTIFY) as notify:
                _, echo = await served.echo()
                assert "echo:in time" in str(await echo.ainvoke({"text": "in time"}))

            notify.assert_not_called()
            assert store.deletions == 0
            assert served.gate.presented[-1] == _FRESH_HEADER
