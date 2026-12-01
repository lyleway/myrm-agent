"""Tests for MCPSecretAuthProvider."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from unittest.mock import AsyncMock

import pytest
from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from myrm_agent_harness.toolkits.mcp.credential_owner import credential_owner_of
from myrm_agent_harness.toolkits.mcp.pool_key import pool_key

from app.services.agent.backends.mcp_secret_auth import (
    _SECRET_REF_PATTERN,
    MCPSecretAuthProvider,
)

_LOGGER = "app.services.agent.backends.mcp_secret_auth"


@pytest.fixture
def mock_secret_store() -> AsyncMock:
    store = AsyncMock()
    store.get_secret = AsyncMock(return_value=None)
    return store


def _lookup(secrets: dict[str, str]) -> Callable[[str, str], Awaitable[str | None]]:
    """A secret store's ``get_secret`` over *secrets*; the dict may change between asks."""

    async def get_secret(agent_id: str, key: str) -> str | None:
        return secrets.get(key)

    return get_secret


def _make_provider(
    templates: dict[str, str],
    store: AsyncMock,
    agent_id: str = "agent-1",
) -> MCPSecretAuthProvider:
    return MCPSecretAuthProvider(
        header_templates=templates,
        secret_store=store,
        agent_id=agent_id,
    )


class TestSecretRefPattern:
    def test_simple_match(self) -> None:
        assert _SECRET_REF_PATTERN.findall("{{secret:MY_KEY}}") == ["MY_KEY"]

    def test_bearer_prefix(self) -> None:
        assert _SECRET_REF_PATTERN.findall("Bearer {{secret:TOKEN}}") == ["TOKEN"]

    def test_multiple_refs(self) -> None:
        refs = _SECRET_REF_PATTERN.findall("{{secret:A}} and {{secret:B}}")
        assert refs == ["A", "B"]

    def test_no_match(self) -> None:
        assert _SECRET_REF_PATTERN.findall("plain-value") == []


class TestGetAuthHeaders:
    @pytest.mark.asyncio
    async def test_empty_templates(self, mock_secret_store: AsyncMock) -> None:
        provider = _make_provider({}, mock_secret_store)
        result = await provider.get_auth_headers("srv", "http://example.com")
        assert result == {}

    @pytest.mark.asyncio
    async def test_plain_header_passthrough(self, mock_secret_store: AsyncMock) -> None:
        provider = _make_provider({"X-Custom": "static-value"}, mock_secret_store)
        result = await provider.get_auth_headers("srv", "http://example.com")
        assert result == {"X-Custom": "static-value"}
        mock_secret_store.get_secret.assert_not_called()

    @pytest.mark.asyncio
    async def test_secret_resolved(self, mock_secret_store: AsyncMock) -> None:
        mock_secret_store.get_secret.return_value = "sk-live-abc123"
        provider = _make_provider(
            {"Authorization": "Bearer {{secret:OPENAI_KEY}}"},
            mock_secret_store,
            agent_id="agent-42",
        )
        result = await provider.get_auth_headers("my-mcp", "http://mcp.local")
        assert result == {"Authorization": "Bearer sk-live-abc123"}
        mock_secret_store.get_secret.assert_awaited_once_with("agent-42", "OPENAI_KEY")

    @pytest.mark.asyncio
    async def test_missing_secret_leaves_the_header_out(self, mock_secret_store: AsyncMock) -> None:
        provider = _make_provider(
            {"Authorization": "Bearer {{secret:MISSING}}", "X-Custom": "static-value"},
            mock_secret_store,
        )
        result = await provider.get_auth_headers("srv", "http://example.com")
        assert result == {"X-Custom": "static-value"}

    @pytest.mark.asyncio
    async def test_one_missing_secret_leaves_the_whole_header_out(self, mock_secret_store: AsyncMock) -> None:
        mock_secret_store.get_secret.side_effect = _lookup({"USER": "admin"})
        provider = _make_provider({"X-Auth": "{{secret:USER}}:{{secret:PASS}}"}, mock_secret_store)
        result = await provider.get_auth_headers("srv", "http://example.com")
        assert result == {}

    @pytest.mark.asyncio
    async def test_a_secret_that_looks_like_a_reference_is_not_expanded(self, mock_secret_store: AsyncMock) -> None:
        mock_secret_store.get_secret.side_effect = _lookup({"A": "{{secret:B}}", "B": "bee"})
        provider = _make_provider({"X-Auth": "{{secret:A}}-{{secret:B}}"}, mock_secret_store)
        result = await provider.get_auth_headers("srv", "http://example.com")
        assert result == {"X-Auth": "{{secret:B}}-bee"}

    @pytest.mark.asyncio
    async def test_a_secret_repeated_in_one_value_is_read_once(self, mock_secret_store: AsyncMock) -> None:
        mock_secret_store.get_secret.return_value = "tok"
        provider = _make_provider({"X-Auth": "{{secret:K}}/{{secret:K}}"}, mock_secret_store)
        result = await provider.get_auth_headers("srv", "http://example.com")
        assert result == {"X-Auth": "tok/tok"}
        mock_secret_store.get_secret.assert_awaited_once_with("agent-1", "K")

    @pytest.mark.asyncio
    async def test_every_ask_reads_the_secret_again(self, mock_secret_store: AsyncMock) -> None:
        mock_secret_store.get_secret.side_effect = ["old", "new"]
        provider = _make_provider({"Authorization": "Bearer {{secret:K}}"}, mock_secret_store)
        first = await provider.get_auth_headers("srv", "http://example.com")
        second = await provider.get_auth_headers("srv", "http://example.com")
        assert (first, second) == ({"Authorization": "Bearer old"}, {"Authorization": "Bearer new"})

    @pytest.mark.asyncio
    async def test_multiple_secrets_in_one_value(self, mock_secret_store: AsyncMock) -> None:
        mock_secret_store.get_secret.side_effect = _lookup({"USER": "admin", "PASS": "s3cret"})
        provider = _make_provider(
            {"X-Auth": "{{secret:USER}}:{{secret:PASS}}"},
            mock_secret_store,
        )
        result = await provider.get_auth_headers("srv", "http://example.com")
        assert result == {"X-Auth": "admin:s3cret"}

    @pytest.mark.asyncio
    async def test_mixed_plain_and_secret_headers(self, mock_secret_store: AsyncMock) -> None:
        mock_secret_store.get_secret.return_value = "token-xyz"
        provider = _make_provider(
            {
                "Content-Type": "application/json",
                "Authorization": "Bearer {{secret:API_TOKEN}}",
            },
            mock_secret_store,
        )
        result = await provider.get_auth_headers("srv", "http://example.com")
        assert result == {
            "Content-Type": "application/json",
            "Authorization": "Bearer token-xyz",
        }


class TestCredentialOwner:
    """The provider reads one agent's secrets; the harness pool keeps sessions of different agents apart."""

    @staticmethod
    def _pool_key_of(provider: MCPSecretAuthProvider) -> str:
        config = MCPConfig(
            name="remote",
            type="streamable_http",
            url="https://mcp.example.com/mcp",
            headers={"Authorization": "Bearer {{secret:TOKEN}}"},
            auth_provider=provider,
        )
        return pool_key([config])

    def test_the_owner_is_the_agent_whose_secrets_it_reads(self, mock_secret_store: AsyncMock) -> None:
        provider = _make_provider({"Authorization": "Bearer {{secret:TOKEN}}"}, mock_secret_store, agent_id="agent-42")

        assert provider.credential_owner == "agent-42"
        assert credential_owner_of(provider) == "agent-42"

    def test_two_agents_with_the_same_template_get_different_pool_keys(self, mock_secret_store: AsyncMock) -> None:
        template = {"Authorization": "Bearer {{secret:TOKEN}}"}

        alice = _make_provider(template, mock_secret_store, agent_id="alice")
        bob = _make_provider(template, mock_secret_store, agent_id="bob")

        assert self._pool_key_of(alice) != self._pool_key_of(bob)

    def test_the_chats_of_one_agent_get_the_same_pool_key(self, mock_secret_store: AsyncMock) -> None:
        template = {"Authorization": "Bearer {{secret:TOKEN}}"}

        first_chat = _make_provider(template, mock_secret_store, agent_id="alice")
        second_chat = _make_provider(template, mock_secret_store, agent_id="alice")

        assert self._pool_key_of(first_chat) == self._pool_key_of(second_chat)


class TestMissingSecretWarning:
    """A missing secret is asked about on every request window; the operator hears of it once per change."""

    @pytest.mark.asyncio
    async def test_reported_once_however_often_it_is_asked(
        self, mock_secret_store: AsyncMock, caplog: pytest.LogCaptureFixture
    ) -> None:
        provider = _make_provider({"Authorization": "Bearer {{secret:MISSING}}"}, mock_secret_store)
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            for _ in range(3):
                await provider.get_auth_headers("srv", "http://example.com")
        messages = [record.getMessage() for record in caplog.records]
        assert len(messages) == 1
        assert "'srv'" in messages[0]
        assert "'Authorization'" in messages[0]
        assert "'MISSING'" in messages[0]

    @pytest.mark.asyncio
    async def test_reported_again_when_it_goes_missing_after_a_recovery(
        self, mock_secret_store: AsyncMock, caplog: pytest.LogCaptureFixture
    ) -> None:
        mock_secret_store.get_secret.side_effect = [None, "tok", None]
        provider = _make_provider({"Authorization": "Bearer {{secret:K}}"}, mock_secret_store)
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            for _ in range(3):
                await provider.get_auth_headers("srv", "http://example.com")
        assert len(caplog.records) == 2

    @pytest.mark.asyncio
    async def test_a_further_missing_secret_is_reported_without_repeating_the_first(
        self, mock_secret_store: AsyncMock, caplog: pytest.LogCaptureFixture
    ) -> None:
        secrets = {"TWO": "two"}
        mock_secret_store.get_secret.side_effect = _lookup(secrets)
        provider = _make_provider({"X-One": "{{secret:ONE}}", "X-Two": "{{secret:TWO}}"}, mock_secret_store)
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            await provider.get_auth_headers("srv", "http://example.com")
            del secrets["TWO"]
            await provider.get_auth_headers("srv", "http://example.com")
        messages = [record.getMessage() for record in caplog.records]
        assert [("'ONE'" in message, "'TWO'" in message) for message in messages] == [(True, False), (False, True)]

    @pytest.mark.asyncio
    async def test_a_secret_value_never_reaches_the_log(
        self, mock_secret_store: AsyncMock, caplog: pytest.LogCaptureFixture
    ) -> None:
        mock_secret_store.get_secret.side_effect = _lookup({"HAVE": "sk-live-abc123"})
        provider = _make_provider({"X-Auth": "{{secret:HAVE}}:{{secret:LACK}}"}, mock_secret_store)
        with caplog.at_level(logging.DEBUG, logger=_LOGGER):
            await provider.get_auth_headers("srv", "http://example.com")
        assert caplog.records
        assert "sk-live-abc123" not in caplog.text
