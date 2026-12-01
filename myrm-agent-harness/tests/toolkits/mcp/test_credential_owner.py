"""Whose credentials a provider presents: what counts as an owner and what does not."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from myrm_agent_harness.toolkits.mcp.credential_owner import credential_owner_of
from myrm_agent_harness.toolkits.mcp.oauth import MCPOAuthConfig, MCPOAuthProvider
from tests.support.mcp_testkit.gated_pool import MutableCredential
from tests.support.mcp_testkit.memory_token_store import MemoryTokenStore


class _Owned:
    def __init__(self, owner: object) -> None:
        self.credential_owner = owner


class _OwnedByProperty:
    """The shape of a provider that reads one agent's store: the owner is a read-only property."""

    def __init__(self, agent_id: str) -> None:
        self._agent_id = agent_id

    @property
    def credential_owner(self) -> str:
        return self._agent_id


def test_a_provider_that_names_an_owner_has_it() -> None:
    assert credential_owner_of(_Owned("agent-1")) == "agent-1"
    assert credential_owner_of(_OwnedByProperty("agent-2")) == "agent-2"


@pytest.mark.parametrize("provider", [None, object(), MutableCredential("Bearer x")], ids=["none", "plain", "stub"])
def test_a_provider_that_names_no_owner_has_none(provider: object | None) -> None:
    assert credential_owner_of(provider) is None


@pytest.mark.parametrize("owner", ["", None, 7, b"agent", MagicMock()], ids=["empty", "none", "int", "bytes", "mock"])
def test_anything_but_a_non_empty_string_is_no_owner(owner: object) -> None:
    """A provider that cannot name its owner as text is never keyed by the identity of whatever it holds."""
    assert credential_owner_of(_Owned(owner)) is None


def test_a_mock_provider_has_no_owner() -> None:
    """A mock answers every attribute; it must not split the sessions of tests that hand out one per chat."""
    assert credential_owner_of(MagicMock()) is None


def test_the_oauth_provider_has_no_owner() -> None:
    """Its token is kept per server name and shared by every agent, so its session is shared too."""
    config = MCPOAuthConfig(
        authorization_endpoint="https://auth.example.com/authorize",
        token_endpoint="https://auth.example.com/token",
        client_id="cid",
    )
    provider = MCPOAuthProvider(server_name="remote", oauth_config=config, token_store=MemoryTokenStore(None))

    assert credential_owner_of(provider) is None
