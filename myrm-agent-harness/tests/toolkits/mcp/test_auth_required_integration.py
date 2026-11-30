"""A server that refuses our credentials is found out from the refusal itself, once, whichever way the session meets it.

The harness cannot tell a rejected credential from any other failure by the words of an error: the MCP SDK reports a
``401`` on a streamable-HTTP request as a generic JSON-RPC error and swallows one on an SSE message post. These tests
run the production pool and actor against a real loopback server that answers ``401`` to what it does not accept, and
check what the user and the model are told, how many times, and what the pool says about the server afterwards, and that
a re-authorization reaches the sessions already in use.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from myrm_agent_harness.toolkits.mcp.connection_pool_types import MCPServerState
from myrm_agent_harness.toolkits.mcp.errors import MCPToolFailure
from tests.support.mcp_testkit.gated_pool import GATED_SERVER_NAME, MutableCredential, Transport, serve_gated

_NOTIFY = "myrm_agent_harness.toolkits.mcp.auth_notify.notify_mcp_auth_expired"
_SERVER = GATED_SERVER_NAME
_GRANTED = "Bearer granted"
_NOTICE = f"MCP server '{_SERVER}' requires re-authorization."


def _text(result: object) -> str:
    return result if isinstance(result, str) else str(result)


class TestACallTheServerRefuses:
    @pytest.mark.parametrize("transport", ["streamable_http", "sse"])
    async def test_the_model_is_told_to_reauthorize_and_the_user_is_notified_once(self, transport: Transport) -> None:
        async with serve_gated(transport, accepted={_GRANTED}) as served:
            connection, echo = await served.echo()
            assert "echo:before" in _text(await echo.ainvoke({"text": "before"}))

            served.gate.accepted.clear()
            with patch(_NOTIFY) as notify:
                first = await echo.ainvoke({"text": "first"})
                second = await echo.ainvoke({"text": "second"})

            for result in (first, second):
                assert isinstance(result, MCPToolFailure)
                assert result.startswith(_NOTICE)
            notify.assert_called_once()
            assert notify.call_args.args[0] == _SERVER
            assert connection.get_server_state(_SERVER) is MCPServerState.AUTH_REQUIRED
            assert served.manager.needs_authorization(_SERVER)

    async def test_the_server_is_usable_again_once_it_accepts_the_credentials(self) -> None:
        async with serve_gated("streamable_http", accepted={_GRANTED}) as served:
            connection, echo = await served.echo()
            served.gate.accepted.clear()
            with patch(_NOTIFY) as notify:
                refused = await echo.ainvoke({"text": "refused"})
                assert isinstance(refused, MCPToolFailure)

                served.gate.accepted.add(_GRANTED)
                assert "echo:again" in _text(await echo.ainvoke({"text": "again"}))
                assert connection.get_server_state(_SERVER) is MCPServerState.CONNECTED
                assert not served.manager.needs_authorization(_SERVER)

                served.gate.accepted.clear()
                assert isinstance(await echo.ainvoke({"text": "refused again"}), MCPToolFailure)

            assert notify.call_count == 2, "a refusal after a recovery is a new loss and is announced again"


class TestAServerThatRefusesFromTheStart:
    @pytest.mark.parametrize("transport", ["streamable_http", "sse"])
    async def test_the_start_fails_loudly_and_the_user_is_notified_once(self, transport: Transport) -> None:
        async with serve_gated(transport, accepted=set()) as served:
            with patch(_NOTIFY) as notify, pytest.raises(RuntimeError, match="failed to start"):
                await served.manager.get_connection([served.config])

            notify.assert_called_once()
            assert notify.call_args.args[0] == _SERVER
            assert served.manager.needs_authorization(_SERVER)

    async def test_the_refusal_outlives_the_session_that_met_it(self) -> None:
        async with serve_gated("streamable_http", accepted=set()) as served:
            with patch(_NOTIFY), pytest.raises(RuntimeError):
                await served.manager.get_connection([served.config])

            assert served.manager.get_server_runtime_status(_SERVER)["state"] == MCPServerState.AUTH_REQUIRED.value

    async def test_a_failed_start_that_is_not_a_refusal_is_not_reported_as_one(self) -> None:
        async with serve_gated("streamable_http", accepted={_GRANTED}) as served:
            served.config = served.config.model_copy(update={"url": f"{served.config.url}-missing"})
            with patch(_NOTIFY) as notify, pytest.raises(RuntimeError):
                await served.manager.get_connection([served.config])

            notify.assert_not_called()
            assert not served.manager.needs_authorization(_SERVER)


class TestAReauthorizationReachesTheSessionsInUse:
    @pytest.mark.parametrize("transport", ["streamable_http", "sse"])
    async def test_a_session_the_server_refused_works_again_once_the_pool_is_told(self, transport: Transport) -> None:
        credential = MutableCredential("Bearer old")
        async with serve_gated(transport, accepted={"Bearer old"}, auth_provider=credential) as served:
            _, echo = await served.echo()
            assert "echo:before" in _text(await echo.ainvoke({"text": "before"}))

            # The old token is revoked and nothing has replaced it: the store still holds it.
            served.gate.accepted.clear()
            with patch(_NOTIFY):
                assert isinstance(await echo.ainvoke({"text": "stale"}), MCPToolFailure)
            assert served.manager.needs_authorization(_SERVER)

            # The user authorizes again: the store holds a new token and the callback tells the pool.
            served.gate.accepted.add("Bearer new")
            credential.value = "Bearer new"
            assert served.manager.refresh_server_auth(_SERVER) is True

            assert "echo:fresh" in _text(await echo.ainvoke({"text": "fresh"}))
            assert not served.manager.needs_authorization(_SERVER)
            assert served.gate.presented[-1] == "Bearer new"

    @pytest.mark.usefixtures("long_cache")
    async def test_reauthorizing_as_another_account_makes_the_next_call_carry_that_account(self) -> None:
        credential = MutableCredential("Bearer account-a")
        accepted = {"Bearer account-a", "Bearer account-b"}
        async with serve_gated("streamable_http", accepted=accepted, auth_provider=credential) as served:
            _, echo = await served.echo()
            await echo.ainvoke({"text": "as a"})
            assert served.gate.presented[-1] == "Bearer account-a"

            credential.value = "Bearer account-b"
            await echo.ainvoke({"text": "still a"})
            assert served.gate.presented[-1] == "Bearer account-a", "the session keeps what it fetched until told"

            assert served.manager.refresh_server_auth(_SERVER) is True

            assert "echo:as b" in _text(await echo.ainvoke({"text": "as b"}))
            assert served.gate.presented[-1] == "Bearer account-b"

    async def test_the_refusal_of_a_server_that_never_started_is_forgotten(self) -> None:
        credential = MutableCredential("Bearer old")
        async with serve_gated("streamable_http", accepted={"Bearer new"}, auth_provider=credential) as served:
            with patch(_NOTIFY), pytest.raises(RuntimeError, match="failed to start"):
                await served.manager.get_connection([served.config])
            assert served.manager.needs_authorization(_SERVER)

            credential.value = "Bearer new"
            assert served.manager.refresh_server_auth(_SERVER) is False, "there is no session to reconnect"
            assert not served.manager.needs_authorization(_SERVER)

            _, echo = await served.echo()
            assert "echo:welcome" in _text(await echo.ainvoke({"text": "welcome"}))
