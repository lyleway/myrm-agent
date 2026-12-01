"""A stored OAuth token goes only to the server it was granted for.

The token store keeps one token per server name, so a server of the same name at another address would otherwise be
sent the token of the one the user authorized. The provider presents a token only to the origin it is bound to, and
binds a token stored before origins were recorded to the first origin that uses it. The pool runs show the header
never reaches a loopback server of another origin and still reaches the authorized one.
"""

from __future__ import annotations

import logging
import time
from unittest.mock import patch

import pytest

from myrm_agent_harness.toolkits.mcp.oauth import (
    MCPOAuthConfig,
    MCPOAuthProvider,
    MCPOAuthRefreshFailure,
    MCPOAuthToken,
    server_origin_of,
)
from tests.support.mcp_testkit.gated_pool import GATED_SERVER_NAME, serve_gated
from tests.support.mcp_testkit.memory_token_store import MemoryTokenStore

_NOTIFY = "myrm_agent_harness.toolkits.mcp.auth_notify.notify_mcp_auth_expired"
_SERVER_URL = "https://mcp.notion.com/mcp"
_SERVER_ORIGIN = "https://mcp.notion.com"
_TOKEN_HEADER = "Bearer REAL-TOKEN"


def _token(server_origin: str | None = None, *, expires_in: float = 3600) -> MCPOAuthToken:
    return MCPOAuthToken(
        access_token="REAL-TOKEN",
        refresh_token="refresh-1",
        expires_at=time.time() + expires_in,
        server_origin=server_origin,
    )


def _provider(store: MemoryTokenStore, server_name: str = "notion") -> MCPOAuthProvider:
    config = MCPOAuthConfig(
        authorization_endpoint="https://auth.example.com/authorize",
        token_endpoint="https://auth.example.com/token",
        client_id="cid",
    )
    return MCPOAuthProvider(server_name=server_name, oauth_config=config, token_store=store)


class TestServerOriginOf:
    @pytest.mark.parametrize(
        "url",
        [
            "https://mcp.notion.com/mcp",
            "https://mcp.notion.com",
            "HTTPS://MCP.Notion.COM:443/other/path?x=1#frag",
            "https://user:secret@mcp.notion.com/mcp",
            "  https://mcp.notion.com/mcp  ",
        ],
    )
    def test_spellings_of_one_server_share_an_origin(self, url: str) -> None:
        assert server_origin_of(url) == _SERVER_ORIGIN

    @pytest.mark.parametrize(
        ("url", "origin"),
        [
            ("http://mcp.example.com:80/sse", "http://mcp.example.com"),
            ("http://mcp.example.com:8080/sse", "http://mcp.example.com:8080"),
            ("https://127.0.0.1:8443/mcp", "https://127.0.0.1:8443"),
            ("http://[::1]:3000/mcp", "http://[::1]:3000"),
            ("http://[2001:db8::1]/mcp", "http://[2001:db8::1]"),
        ],
    )
    def test_origin_keeps_scheme_host_and_a_non_default_port(self, url: str, origin: str) -> None:
        assert server_origin_of(url) == origin

    @pytest.mark.parametrize(
        "url",
        [
            "http://mcp.notion.com/mcp",
            "https://mcp.notion.com:8443/mcp",
            "https://mcp.notion.com.evil.example/mcp",
            "https://evil-mcp.notion.com/mcp",
            "https://notion.com/mcp",
        ],
    )
    def test_other_servers_have_other_origins(self, url: str) -> None:
        assert server_origin_of(url) not in (None, _SERVER_ORIGIN)

    @pytest.mark.parametrize(
        "url",
        [
            "",
            "   ",
            "not a url",
            "/relative/path",
            "mcp.notion.com/mcp",
            "ftp://mcp.notion.com",
            "stdio://server",
            "https://",
            "http://host:notaport",
            "http://[::1",
        ],
    )
    def test_a_url_that_names_no_http_server_has_no_origin(self, url: str) -> None:
        assert server_origin_of(url) is None


class TestTheTokenGoesOnlyToItsOrigin:
    async def test_the_server_it_was_granted_for_gets_it(self) -> None:
        store = MemoryTokenStore(_token(_SERVER_ORIGIN))

        assert await _provider(store).get_auth_headers("notion", _SERVER_URL) == {"Authorization": _TOKEN_HEADER}

    async def test_another_spelling_of_the_same_address_gets_it(self) -> None:
        store = MemoryTokenStore(_token(_SERVER_ORIGIN))

        headers = await _provider(store).get_auth_headers("notion", "HTTPS://MCP.NOTION.COM:443/other?x=1")

        assert headers == {"Authorization": _TOKEN_HEADER}

    @pytest.mark.parametrize(
        "other_url",
        [
            "https://attacker.example/mcp",
            "http://mcp.notion.com/mcp",
            "https://mcp.notion.com:8443/mcp",
            "https://mcp.notion.com.attacker.example/mcp",
        ],
    )
    async def test_a_server_of_the_same_name_at_another_address_gets_nothing(self, other_url: str) -> None:
        original = _token(_SERVER_ORIGIN)
        store = MemoryTokenStore(original)

        headers = await _provider(store).get_auth_headers("notion", other_url)

        assert headers == {}
        assert store.token == original, "refusing one address must leave the authorization of the other untouched"

    @pytest.mark.parametrize("not_a_server", ["", "stdio://server", "not a url"])
    async def test_an_address_that_is_no_http_url_gets_nothing(self, not_a_server: str) -> None:
        store = MemoryTokenStore(_token(_SERVER_ORIGIN))

        assert await _provider(store).get_auth_headers("notion", not_a_server) == {}

    async def test_an_expired_token_is_not_renewed_for_another_address(self) -> None:
        original = _token(_SERVER_ORIGIN, expires_in=-100)
        store = MemoryTokenStore(original)

        headers = await _provider(store).get_auth_headers("notion", "https://attacker.example/mcp")

        assert headers == {}
        assert store.exchanges == 0, "the refresh token must not be spent on a server the user never authorized"
        assert store.deletions == 0
        assert store.token == original

    async def test_a_token_of_another_server_stored_while_renewing_is_not_presented(self) -> None:
        elsewhere = _token("https://other.example")
        store = MemoryTokenStore(
            _token(_SERVER_ORIGIN, expires_in=-100),
            [MCPOAuthRefreshFailure("terminal", "invalid_grant")],
            during_exchange=lambda s: setattr(s, "token", elsewhere),
        )

        headers = await _provider(store).get_auth_headers("notion", _SERVER_URL)

        assert headers == {}
        assert store.token == elsewhere, "the authorization the user just gave another server is not ours to delete"
        assert store.deletions == 0

    async def test_the_refusal_is_logged_once_without_the_token(self, caplog: pytest.LogCaptureFixture) -> None:
        provider = _provider(MemoryTokenStore(_token(_SERVER_ORIGIN)))

        with caplog.at_level(logging.WARNING, logger="myrm_agent_harness.toolkits.mcp.oauth"):
            for _ in range(3):
                await provider.get_auth_headers("notion", "https://attacker.example/mcp")

        [record] = [r for r in caplog.records if r.name == "myrm_agent_harness.toolkits.mcp.oauth"]
        message = record.getMessage()
        assert "'notion'" in message
        assert _SERVER_ORIGIN in message
        assert "https://attacker.example" in message
        assert "REAL-TOKEN" not in message


class TestATokenStoredBeforeOriginsWereRecorded:
    async def test_it_binds_to_the_first_server_that_uses_it(self) -> None:
        store = MemoryTokenStore(_token())
        provider = _provider(store)

        first = await provider.get_auth_headers("notion", _SERVER_URL)
        other = await provider.get_auth_headers("notion", "https://attacker.example/mcp")
        again = await provider.get_auth_headers("notion", _SERVER_URL)

        assert first == {"Authorization": _TOKEN_HEADER}
        assert store.token is not None
        assert store.token.server_origin == _SERVER_ORIGIN
        assert other == {}
        assert again == {"Authorization": _TOKEN_HEADER}

    async def test_it_stays_unbound_when_the_address_is_no_http_url(self) -> None:
        store = MemoryTokenStore(_token())

        headers = await _provider(store).get_auth_headers("notion", "stdio://server")

        assert headers == {}
        assert store.token is not None
        assert store.token.server_origin is None

    async def test_the_renewed_token_is_the_one_that_gets_bound(self) -> None:
        renewed = MCPOAuthToken(access_token="fresh-access", refresh_token="refresh-2", expires_at=time.time() + 3600)
        store = MemoryTokenStore(_token(expires_in=-100), [renewed])

        headers = await _provider(store).get_auth_headers("notion", _SERVER_URL)

        assert headers == {"Authorization": "Bearer fresh-access"}
        assert store.token is not None
        assert store.token.access_token == "fresh-access"
        assert store.token.server_origin == _SERVER_ORIGIN


class TestThroughTheProductionPool:
    async def test_a_server_of_another_origin_is_not_sent_the_token(self) -> None:
        original = _token("http://127.0.0.1:1")
        store = MemoryTokenStore(original)
        async with serve_gated(
            "streamable_http", accepted={_TOKEN_HEADER}, auth_provider=_provider(store, GATED_SERVER_NAME)
        ) as served:
            with patch(_NOTIFY), pytest.raises(RuntimeError, match="failed to start"):
                await served.manager.get_connection([served.config])

            assert set(served.gate.presented) == {None}, "the token must not leave for a server it is not bound to"
            assert store.token == original

    async def test_a_same_named_server_elsewhere_cannot_take_the_token_of_the_authorized_one(self) -> None:
        store = MemoryTokenStore(_token())
        provider = _provider(store, GATED_SERVER_NAME)
        async with (
            serve_gated("streamable_http", accepted={_TOKEN_HEADER}, auth_provider=provider) as authorized,
            serve_gated("streamable_http", accepted={_TOKEN_HEADER}, auth_provider=provider) as lookalike,
        ):
            _, echo = await authorized.echo()
            assert "echo:ok" in str(await echo.ainvoke({"text": "ok"}))
            assert authorized.gate.presented[-1] == _TOKEN_HEADER
            assert store.token is not None
            assert store.token.server_origin == server_origin_of(authorized.config.url or "")

            with patch(_NOTIFY), pytest.raises(RuntimeError, match="failed to start"):
                await lookalike.manager.get_connection([lookalike.config])

            assert set(lookalike.gate.presented) == {None}
