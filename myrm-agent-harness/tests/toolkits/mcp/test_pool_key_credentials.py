"""A session made without an auth provider is not handed to a config that has one, nor the other way round.

The provider decides what a session presents to the server: it supplies the credentials of every request and takes over
the ``{{secret:..}}`` headers. A config with a provider served by a session that was connected without one would go out
unauthorized although the user has authorized the server, and a caller that connects before any chat assembles its
configs (a background sync) is such a caller. Every chat builds its own provider object, so what separates sessions is
whether a provider is set, never which one. These tests run the production pool against a real loopback server that
admits requests without credentials as well as with them, over both HTTP transports.
"""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import patch

import pytest

from tests.support.mcp_testkit.gated_pool import GatedPool, MutableCredential, Transport, serve_gated

_TRANSPORTS: tuple[Transport, ...] = ("streamable_http", "sse")
_AUTHORIZED = "Bearer authorized"
_NOTIFY = "myrm_agent_harness.toolkits.mcp.auth_notify.notify_mcp_auth_expired"


def _without_provider(served: GatedPool) -> GatedPool:
    return replace(served, config=served.config.model_copy(update={"headers": None}))


def _with_own_provider(served: GatedPool) -> GatedPool:
    """The same server asked for by a config that carries a provider of its own, as every chat builds one."""
    config = _without_provider(served).config.model_copy(update={"auth_provider": MutableCredential(_AUTHORIZED)})
    return replace(served, config=config)


@pytest.mark.parametrize("transport", _TRANSPORTS)
class TestConfigsThatDifferInHavingAnAuthProvider:
    async def test_a_config_with_a_provider_is_not_served_by_a_session_connected_without_one(
        self, transport: Transport
    ) -> None:
        async with serve_gated(transport, accepted={None, _AUTHORIZED}) as served:
            anonymous_connection, _ = await _without_provider(served).echo()

            authorized_connection, echo = await _with_own_provider(served).echo()
            await echo.ainvoke({"text": "hello"})

            assert authorized_connection is not anonymous_connection
            assert served.gate.presented[-1] == _AUTHORIZED

    async def test_a_config_without_a_provider_is_not_served_by_a_session_connected_with_one(
        self, transport: Transport
    ) -> None:
        async with serve_gated(transport, accepted={None, _AUTHORIZED}) as served:
            authorized_connection, _ = await _with_own_provider(served).echo()

            anonymous_connection, echo = await _without_provider(served).echo()
            await echo.ainvoke({"text": "hello"})

            assert anonymous_connection is not authorized_connection
            assert served.gate.presented[-1] is None

    async def test_configs_with_a_provider_each_share_one_session(self, transport: Transport) -> None:
        async with serve_gated(transport, accepted={_AUTHORIZED}) as served:
            first_connection, _ = await _with_own_provider(served).echo()
            second_connection, _ = await _with_own_provider(served).echo()

            assert first_connection is second_connection

    async def test_a_start_the_server_refused_does_not_hold_back_a_config_that_has_a_provider(
        self, transport: Transport
    ) -> None:
        """The failed start and its cooldown belong to the config that made it, not to the server's other callers."""
        async with serve_gated(transport, accepted={_AUTHORIZED}) as served:
            with patch(_NOTIFY), pytest.raises(RuntimeError, match="failed to start"):
                await _without_provider(served).echo()

            _, echo = await _with_own_provider(served).echo()

            assert "echo:hello" in str(await echo.ainvoke({"text": "hello"}))
