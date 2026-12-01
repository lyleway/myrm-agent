"""Agents that present different credentials to one server are not served by one session.

The pool shares one warm session per distinct config, and a session presents what its auth provider answers. Two agents
that configure the same remote server with ``{{secret:..}}`` headers build equal configs (their secrets live in their own
stores), so one session would present the secret of whichever agent connected first on behalf of both. A provider that
says whose credentials it presents (``credential_owner``) gives each owner a session of its own, while the chats of one
owner, each with a provider object of its own, still share one. These tests run the production pool against a real
loopback server that serves each owner's credential and refuses every other, over both HTTP transports.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from tests.support.mcp_testkit.gated_pool import GatedPool, MutableCredential, OwnedCredential, Transport, serve_gated

_TRANSPORTS: tuple[Transport, ...] = ("streamable_http", "sse")
_NOTIFY = "myrm_agent_harness.toolkits.mcp.auth_notify.notify_mcp_auth_expired"


def _as_agent(served: GatedPool, owner: str) -> GatedPool:
    """The server as a chat of agent *owner* asks for it: that agent's credential in a provider built for the chat."""
    return served.presenting(OwnedCredential(owner))


def _pooled(served: GatedPool) -> object:
    return served.manager.get_stats()["total_connections"]


@pytest.mark.parametrize("transport", _TRANSPORTS)
class TestAgentsThatPresentTheirOwnCredentials:
    async def test_each_agent_is_served_by_a_session_that_presents_its_own_credential(
        self, transport: Transport
    ) -> None:
        async with serve_gated(transport, accepted={"Bearer alice", "Bearer bob"}) as served:
            alice_connection, alice_echo = await _as_agent(served, "alice").echo()
            bob_connection, bob_echo = await _as_agent(served, "bob").echo()

            before = len(served.gate.presented)
            await alice_echo.ainvoke({"text": "from alice"})
            assert set(served.gate.presented[before:]) == {"Bearer alice"}

            before = len(served.gate.presented)
            await bob_echo.ainvoke({"text": "from bob"})
            assert set(served.gate.presented[before:]) == {"Bearer bob"}
            assert alice_connection is not bob_connection

    async def test_the_chats_of_one_agent_share_a_session_and_the_pool_grows_by_one_per_agent(
        self, transport: Transport
    ) -> None:
        async with serve_gated(transport, accepted={"Bearer alice", "Bearer bob"}) as served:
            first_connection, _ = await _as_agent(served, "alice").echo()
            second_connection, _ = await _as_agent(served, "alice").echo()
            assert first_connection is second_connection
            assert _pooled(served) == 1

            await _as_agent(served, "bob").echo()

            assert _pooled(served) == 2

    async def test_a_credential_that_belongs_to_an_agent_is_not_served_by_a_session_of_a_shared_one(
        self, transport: Transport
    ) -> None:
        async with serve_gated(transport, accepted={"Bearer alice", "Bearer shared"}) as served:
            shared = served.presenting(MutableCredential("Bearer shared"))

            shared_connection, _ = await shared.echo()
            alice_connection, alice_echo = await _as_agent(served, "alice").echo()
            before = len(served.gate.presented)
            await alice_echo.ainvoke({"text": "hello"})

            assert alice_connection is not shared_connection
            assert set(served.gate.presented[before:]) == {"Bearer alice"}
            assert _pooled(served) == 2

    async def test_a_start_the_server_refused_to_one_agent_does_not_hold_back_another(
        self, transport: Transport
    ) -> None:
        """The failed start and its cooldown belong to the session that made it, not to the server's other callers."""
        async with serve_gated(transport, accepted={"Bearer bob"}) as served:
            with patch(_NOTIFY), pytest.raises(RuntimeError, match="failed to start"):
                await _as_agent(served, "alice").echo()

            _, bob_echo = await _as_agent(served, "bob").echo()

            assert "echo:hello" in str(await bob_echo.ainvoke({"text": "hello"}))
