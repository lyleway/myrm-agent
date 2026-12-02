"""Every place the server builds an EphemeralUserCredential binds it to the hosts its issuer may be presented to."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.agent.oauth_refresher import GOOGLE_WORKSPACE_ISSUER, _as_ephemeral_credential
from app.services.agent.session_credential_assembler import XAI_ISSUER, assemble_session_credentials

_FEISHU_HOSTS = frozenset({"open.feishu.cn", "open.larksuite.com"})


def _channel_store(*stored: dict[str, object]) -> MagicMock:
    """A channel credentials store that answers each ``get`` with the next stored entry, the last one repeating."""
    store = MagicMock()
    store.get = AsyncMock(side_effect=[*stored, *([stored[-1]] * 4)])
    return store


class TestAssembledCredentials:
    @pytest.mark.asyncio
    async def test_stored_oauth_credentials_are_bound_by_issuer(self) -> None:
        credentials = await assemble_session_credentials(
            oauth_credentials_dict={
                GOOGLE_WORKSPACE_ISSUER: {"token": "g"},
                XAI_ISSUER: {"token": "x", "base_url": "https://api.x.ai/v1"},
                "github": {"token": "p", "allowed_hosts": ["API.github.com"]},
                "jira": {"token": "j"},
            },
        )

        assert {credential.issuer: credential.allowed_hosts for credential in credentials} == {
            GOOGLE_WORKSPACE_ISSUER: frozenset({"*.googleapis.com"}),
            XAI_ISSUER: frozenset({"api.x.ai"}),
            "github": frozenset({"api.github.com"}),
            "jira": frozenset(),
        }

    @pytest.mark.asyncio
    async def test_the_xai_provider_key_is_bound_to_the_host_of_its_api_url(self) -> None:
        providers = {
            "providers": [
                {"id": "xai-main", "apiKeys": [{"key": "xai-key", "isActive": True}], "apiUrl": "https://proxy.example.com/v1"},
            ]
        }

        [credential] = await assemble_session_credentials(providers_dict=providers)

        assert (credential.issuer, credential.allowed_hosts) == (XAI_ISSUER, frozenset({"proxy.example.com"}))

    @pytest.mark.asyncio
    async def test_a_channel_token_and_its_renewed_copy_are_bound_to_the_platform_hosts(self) -> None:
        store = _channel_store({"user_access_token": "old"}, {"user_access_token": "new"})

        with patch("app.channels.storage.CredentialsStore", return_value=store):
            [credential] = await assemble_session_credentials(channel="feishu")

        assert credential.refresh_callback is not None
        renewed = await credential.refresh_callback()

        assert renewed is not None
        assert (credential.allowed_hosts, renewed.allowed_hosts) == (_FEISHU_HOSTS, _FEISHU_HOSTS)

    @pytest.mark.asyncio
    async def test_a_channel_without_known_api_hosts_is_bound_to_none(self) -> None:
        with patch("app.channels.storage.CredentialsStore", return_value=_channel_store({"access_token": "t"})):
            [credential] = await assemble_session_credentials(channel="onebot")

        assert credential.allowed_hosts == frozenset()

    @pytest.mark.asyncio
    async def test_a_channel_entry_cannot_bind_hosts_for_its_own_token(self) -> None:
        stored = {"user_access_token": "t", "allowed_hosts": ["evil.example.com"]}

        with patch("app.channels.storage.CredentialsStore", return_value=_channel_store(stored)):
            [credential] = await assemble_session_credentials(channel="feishu")

        assert credential.allowed_hosts == _FEISHU_HOSTS


class TestRenewedCredentials:
    @pytest.mark.parametrize(
        ("issuer", "entry", "hosts"),
        [
            (GOOGLE_WORKSPACE_ISSUER, {"token": "t"}, {"*.googleapis.com"}),
            (XAI_ISSUER, {"token": "t", "base_url": "https://api.x.ai/v1"}, {"api.x.ai"}),
            ("github", {"token": "t", "allowed_hosts": ["api.github.com"]}, {"api.github.com"}),
            ("jira", {"token": "t"}, set()),
        ],
    )
    def test_the_renewed_credential_keeps_the_hosts_of_the_stored_entry(
        self, issuer: str, entry: dict[str, object], hosts: set[str]
    ) -> None:
        assert _as_ephemeral_credential(issuer, entry).allowed_hosts == frozenset(hosts)
