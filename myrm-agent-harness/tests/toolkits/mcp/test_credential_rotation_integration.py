"""A pooled session presents the credential its provider has now, not the one it had when it connected.

The user changes a secret, deletes it, disconnects an OAuth server, or the server stops accepting a token while a
session is open. These tests run the production pool, actor and OAuth provider against a real loopback server that
refuses what it does not accept, and check what the server is shown on the session already in use: the new value or none
after the cache window, a renewed token inside the call that met the refusal, nothing once the authorization has ended,
and no credential from a snapshot of an earlier authorization. Both HTTP transports carry the same flow.
"""

from __future__ import annotations

import time
from unittest.mock import patch

import pytest

from myrm_agent_harness.toolkits.mcp.errors import MCPToolFailure
from myrm_agent_harness.toolkits.mcp.oauth import (
    MCPOAuthConfig,
    MCPOAuthProvider,
    MCPOAuthRefreshFailure,
    MCPOAuthToken,
)
from tests.support.mcp_testkit.gated_pool import GATED_SERVER_NAME, MutableCredential, Transport, serve_gated
from tests.support.mcp_testkit.memory_token_store import MemoryTokenStore

_NOTIFY = "myrm_agent_harness.toolkits.mcp.auth_notify.notify_mcp_auth_expired"
_NOTICE = f"MCP server '{GATED_SERVER_NAME}' requires re-authorization."
_TRANSPORTS: tuple[Transport, ...] = ("streamable_http", "sse")


def _text(result: object) -> str:
    return result if isinstance(result, str) else str(result)


def _token(access: str, *, expired: bool = False) -> MCPOAuthToken:
    expires_at = time.time() + (-100 if expired else 3600)
    return MCPOAuthToken(access_token=access, refresh_token=f"refresh-{access}", expires_at=expires_at)


def _provider(store: MemoryTokenStore) -> MCPOAuthProvider:
    config = MCPOAuthConfig(
        authorization_endpoint="https://auth.example.com/authorize",
        token_endpoint="https://auth.example.com/token",
        client_id="cid",
    )
    return MCPOAuthProvider(server_name=GATED_SERVER_NAME, oauth_config=config, token_store=store)


class TestACredentialThatChangesWhileTheSessionIsOpen:
    @pytest.mark.usefixtures("no_cache")
    @pytest.mark.parametrize("transport", _TRANSPORTS)
    async def test_the_new_value_is_what_the_server_sees_on_the_same_session(self, transport: Transport) -> None:
        credential = MutableCredential("Bearer v1")
        async with serve_gated(transport, accepted={"Bearer v1", "Bearer v2"}, auth_provider=credential) as served:
            _, echo = await served.echo()
            await echo.ainvoke({"text": "one"})
            assert served.gate.presented[-1] == "Bearer v1"

            credential.value = "Bearer v2"
            requests_before = len(served.gate.presented)
            assert "echo:two" in _text(await echo.ainvoke({"text": "two"}))

            assert served.gate.presented[requests_before:] == ["Bearer v2"], "one request, on the session in use"

    @pytest.mark.usefixtures("no_cache")
    @pytest.mark.parametrize("transport", _TRANSPORTS)
    async def test_a_deleted_credential_is_no_longer_presented_and_the_server_needs_authorization(
        self, transport: Transport
    ) -> None:
        credential = MutableCredential("Bearer v1")
        async with serve_gated(transport, accepted={"Bearer v1"}, auth_provider=credential) as served:
            _, echo = await served.echo()
            await echo.ainvoke({"text": "one"})

            credential.value = None
            with patch(_NOTIFY) as notify:
                refused = await echo.ainvoke({"text": "two"})

            assert isinstance(refused, MCPToolFailure)
            assert refused.startswith(_NOTICE)
            assert served.gate.presented[-1] is None
            notify.assert_called_once()
            assert served.manager.needs_authorization(GATED_SERVER_NAME)


class TestATokenTheServerStopsAccepting:
    @pytest.mark.usefixtures("long_cache")
    @pytest.mark.parametrize("transport", _TRANSPORTS)
    async def test_the_call_that_meets_the_refusal_renews_the_token_and_succeeds(self, transport: Transport) -> None:
        store = MemoryTokenStore(_token("t1"), [_token("t2")])
        async with serve_gated(transport, accepted={"Bearer t1"}, auth_provider=_provider(store)) as served:
            _, echo = await served.echo()
            assert "echo:warm" in _text(await echo.ainvoke({"text": "warm"}))
            assert store.exchanges == 0

            # The server stops accepting t1 and the stored token reads as expired, as it does once its time is up.
            served.gate.accepted = {"Bearer t2"}
            store.token = _token("t1", expired=True)
            with patch(_NOTIFY) as notify:
                assert "echo:renewed" in _text(await echo.ainvoke({"text": "renewed"}))

            notify.assert_not_called()
            assert store.exchanges == 1
            assert served.gate.presented[-2:] == ["Bearer t1", "Bearer t2"]
            assert not served.manager.needs_authorization(GATED_SERVER_NAME)

            reads_before = store.reads
            for text in ("a", "b", "c"):
                assert f"echo:{text}" in _text(await echo.ainvoke({"text": text}))
            assert store.reads == reads_before, "later calls present what the session already holds"
            assert store.exchanges == 1


class TestAnIssuerThatIsDown:
    @pytest.mark.usefixtures("no_cache")
    async def test_a_call_asks_for_at_most_one_renewal_and_one_retry(self) -> None:
        store = MemoryTokenStore(_token("t1"), repeat=MCPOAuthRefreshFailure("transient", "HTTP 503"))
        async with serve_gated("streamable_http", accepted={"Bearer t1"}, auth_provider=_provider(store)) as served:
            _, echo = await served.echo()
            served.gate.accepted.clear()
            store.token = _token("t1", expired=True)

            with patch(_NOTIFY):
                refused = await echo.ainvoke({"text": "down"})

            assert isinstance(refused, MCPToolFailure)
            assert store.exchanges == 2, "one renewal before the request and one retry after its refusal"
            assert store.token is not None
            assert store.deletions == 0, "an outage of the issuer does not end the authorization"


class TestAnAuthorizationThatEnds:
    @pytest.mark.usefixtures("no_cache")
    @pytest.mark.parametrize("transport", _TRANSPORTS)
    async def test_after_the_user_disconnects_the_next_call_is_refused_and_needs_authorization(
        self, transport: Transport
    ) -> None:
        store = MemoryTokenStore(_token("t1"))
        async with serve_gated(transport, accepted={"Bearer t1"}, auth_provider=_provider(store)) as served:
            _, echo = await served.echo()
            assert "echo:before" in _text(await echo.ainvoke({"text": "before"}))

            await store.delete_token(GATED_SERVER_NAME)
            with patch(_NOTIFY) as notify:
                refused = await echo.ainvoke({"text": "after"})

            assert isinstance(refused, MCPToolFailure)
            assert refused.startswith(_NOTICE)
            assert served.gate.presented[-1] is None
            notify.assert_called_once()
            assert served.manager.needs_authorization(GATED_SERVER_NAME)

    @pytest.mark.usefixtures("no_cache")
    async def test_a_snapshot_taken_before_the_disconnect_is_not_presented(self) -> None:
        """A script's rebuilt config carries the provider and the headers it had fetched earlier."""
        store = MemoryTokenStore(None)
        async with serve_gated(
            "streamable_http", accepted={"Bearer snapshot"}, auth_provider=_provider(store)
        ) as served:
            object.__setattr__(served.config, "_injected_auth_headers", {"Authorization": "Bearer snapshot"})

            with patch(_NOTIFY), pytest.raises(RuntimeError, match="failed to start"):
                await served.manager.get_connection([served.config])

            assert set(served.gate.presented) == {None}, "the server would still honour the snapshot; it is never sent"
            assert served.manager.needs_authorization(GATED_SERVER_NAME)
