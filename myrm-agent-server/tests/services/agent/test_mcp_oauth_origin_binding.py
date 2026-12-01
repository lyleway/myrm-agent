"""An MCP OAuth token goes only to the server it was granted for, against the real encrypted token store.

The store keeps one token per server name. A token carries the origin of the server the user authorized, keeps it
through refreshes, and a token stored before origins were recorded gets the origin of the first server that uses it
without anything else about it changing. Behind the injection every chat goes through, a same-named server at another
address is handed a provider that presents nothing.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from typing import Literal
from unittest.mock import MagicMock, patch

import pytest
from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from myrm_agent_harness.toolkits.mcp.oauth import MCPOAuthConfig, MCPOAuthProvider, MCPOAuthToken
from sqlalchemy import delete

from app.ai_agents.general_agent.factory.support import _try_inject_mcp_oauth
from app.database.connection import get_session
from app.database.models import UserConfig
from app.services.agent.backends.mcp_oauth_store import DatabaseMCPOAuthTokenStore

CONFIG_KEY = "mcpOAuthTokens"
SERVER_NAME = "notion-origin-test"
AUTHORIZED_URL = "https://mcp.notion.com/mcp"
AUTHORIZED_ORIGIN = "https://mcp.notion.com"
OTHER_URL = "https://attacker.example/mcp"
OTHER_ORIGIN = "https://attacker.example"
TOKEN_HEADER = {"Authorization": "Bearer REAL-TOKEN"}


def _oauth_config() -> MCPOAuthConfig:
    return MCPOAuthConfig(
        authorization_endpoint="",
        token_endpoint="https://api.example.com/oauth/token",
        client_id="client-id",
        client_secret="client-secret",
    )


def _token(server_origin: str | None = None, *, access_token: str = "REAL-TOKEN", expires_in: float = 3600) -> MCPOAuthToken:
    return MCPOAuthToken(
        access_token=access_token,
        refresh_token="refresh-token",
        expires_at=time.time() + expires_in,
        scope="read",
        server_origin=server_origin,
    )


async def _clear_tokens() -> None:
    async with get_session() as db:
        await db.execute(delete(UserConfig).where(UserConfig.config_key == CONFIG_KEY))
        await db.commit()


@pytest.fixture
async def store() -> AsyncIterator[DatabaseMCPOAuthTokenStore]:
    await _clear_tokens()
    yield DatabaseMCPOAuthTokenStore()
    await _clear_tokens()


def _refresh_grant(access_token: str = "fresh-token") -> MagicMock:
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {"access_token": access_token, "expires_in": 3600}
    return response


class TestTheBindingIsStored:
    async def test_a_token_saved_with_its_origin_keeps_it_through_a_refresh(self, store: DatabaseMCPOAuthTokenStore) -> None:
        await store.save_token_with_config(SERVER_NAME, _token(AUTHORIZED_ORIGIN, expires_in=-100), _oauth_config())

        with patch("httpx.AsyncClient.post", return_value=_refresh_grant()):
            renewed = await store.refresh_token_exchange(SERVER_NAME, _oauth_config(), "refresh-token")

        assert isinstance(renewed, MCPOAuthToken)
        assert renewed.server_origin == AUTHORIZED_ORIGIN
        stored = await store.get_token(SERVER_NAME)
        assert stored is not None
        assert stored.access_token == "fresh-token"
        assert stored.server_origin == AUTHORIZED_ORIGIN
        assert await store.get_oauth_config(SERVER_NAME) is not None, "the refresh keeps the issuer settings too"

    async def test_binding_gives_an_unbound_token_its_origin_and_changes_nothing_else(
        self, store: DatabaseMCPOAuthTokenStore
    ) -> None:
        before = _token()
        await store.save_token_with_config(SERVER_NAME, before, _oauth_config())

        await store.bind_server_origin(SERVER_NAME, AUTHORIZED_ORIGIN)

        stored = await store.get_token(SERVER_NAME)
        assert stored == before.model_copy(update={"server_origin": AUTHORIZED_ORIGIN})
        config = await store.get_oauth_config(SERVER_NAME)
        assert config is not None
        assert config.token_endpoint == "https://api.example.com/oauth/token"
        assert config.client_secret == "client-secret"

    async def test_binding_never_replaces_an_origin_the_token_already_has(self, store: DatabaseMCPOAuthTokenStore) -> None:
        await store.save_token_with_config(SERVER_NAME, _token(AUTHORIZED_ORIGIN), _oauth_config())

        await store.bind_server_origin(SERVER_NAME, OTHER_ORIGIN)

        stored = await store.get_token(SERVER_NAME)
        assert stored is not None
        assert stored.server_origin == AUTHORIZED_ORIGIN

    async def test_binding_a_disconnected_server_does_not_bring_it_back(self, store: DatabaseMCPOAuthTokenStore) -> None:
        await store.bind_server_origin(SERVER_NAME, AUTHORIZED_ORIGIN)

        assert await store.get_token(SERVER_NAME) is None
        assert await store.list_connected_servers() == []

    async def test_binding_keeps_the_token_a_refresh_stored_in_the_meantime(self, store: DatabaseMCPOAuthTokenStore) -> None:
        await store.save_token_with_config(SERVER_NAME, _token(access_token="read-by-the-provider"), _oauth_config())
        await store.save_token(SERVER_NAME, _token(access_token="stored-by-a-refresh"))

        await store.bind_server_origin(SERVER_NAME, AUTHORIZED_ORIGIN)

        stored = await store.get_token(SERVER_NAME)
        assert stored is not None
        assert stored.access_token == "stored-by-a-refresh"
        assert stored.server_origin == AUTHORIZED_ORIGIN


class TestAProviderOverTheRealStore:
    def _provider(self, store: DatabaseMCPOAuthTokenStore) -> MCPOAuthProvider:
        return MCPOAuthProvider(server_name=SERVER_NAME, oauth_config=_oauth_config(), token_store=store)

    async def test_a_token_stored_before_origins_were_recorded_binds_to_the_first_server_that_uses_it(
        self, store: DatabaseMCPOAuthTokenStore
    ) -> None:
        await store.save_token_with_config(SERVER_NAME, _token(), _oauth_config())
        provider = self._provider(store)

        first = await provider.get_auth_headers(SERVER_NAME, AUTHORIZED_URL)
        other = await provider.get_auth_headers(SERVER_NAME, OTHER_URL)

        assert first == TOKEN_HEADER
        assert other == {}
        stored = await store.get_token(SERVER_NAME)
        assert stored is not None
        assert stored.server_origin == AUTHORIZED_ORIGIN

    async def test_a_bound_token_is_renewed_for_its_server_and_refused_to_another(
        self, store: DatabaseMCPOAuthTokenStore
    ) -> None:
        await store.save_token_with_config(SERVER_NAME, _token(AUTHORIZED_ORIGIN, expires_in=-100), _oauth_config())
        provider = self._provider(store)

        with patch("httpx.AsyncClient.post", return_value=_refresh_grant()) as post:
            refused = await provider.get_auth_headers(SERVER_NAME, OTHER_URL)
            assert post.call_count == 0, "the refresh token must not be spent for a server the user did not authorize"
            granted = await provider.get_auth_headers(SERVER_NAME, AUTHORIZED_URL)
            refused_again = await provider.get_auth_headers(SERVER_NAME, OTHER_URL)

        assert refused == {}
        assert granted == {"Authorization": "Bearer fresh-token"}
        assert refused_again == {}
        stored = await store.get_token(SERVER_NAME)
        assert stored is not None
        assert stored.server_origin == AUTHORIZED_ORIGIN


class TestBehindTheInjectionEveryChatGoesThrough:
    @pytest.mark.parametrize("transport", ["sse", "streamable_http"])
    async def test_a_same_named_server_at_another_address_is_not_sent_the_token(
        self, store: DatabaseMCPOAuthTokenStore, transport: Literal["sse", "streamable_http"]
    ) -> None:
        await store.save_token_with_config(SERVER_NAME, _token(AUTHORIZED_ORIGIN), _oauth_config())
        authorized = MCPConfig(name=SERVER_NAME, type=transport, url=AUTHORIZED_URL)
        lookalike = MCPConfig(name=SERVER_NAME, type=transport, url=OTHER_URL)

        with patch("app.services.agent.backends.mcp_oauth_store.get_mcp_oauth_token_store", return_value=store):
            prepared_authorized = await _try_inject_mcp_oauth(authorized)
            prepared_lookalike = await _try_inject_mcp_oauth(lookalike)

        assert prepared_authorized.auth_provider is not None
        assert prepared_lookalike.auth_provider is not None
        assert await prepared_authorized.auth_provider.get_auth_headers(SERVER_NAME, AUTHORIZED_URL) == TOKEN_HEADER
        assert await prepared_lookalike.auth_provider.get_auth_headers(SERVER_NAME, OTHER_URL) == {}
