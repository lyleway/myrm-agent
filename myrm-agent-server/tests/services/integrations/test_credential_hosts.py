"""Tests for credential_hosts: which hosts a stored credential may be presented to."""

from __future__ import annotations

import pytest

from app.services.agent.oauth_refresher import GOOGLE_WORKSPACE_ISSUER
from app.services.agent.session_credential_assembler import XAI_ISSUER
from app.services.integrations.credential_hosts import credential_allowed_hosts, normalize_allowed_hosts


class TestNormalizeAllowedHosts:
    def test_hosts_are_lowercased_and_trimmed(self) -> None:
        assert normalize_allowed_hosts([" API.GitHub.com ", "*.GitHubUserContent.com"]) == frozenset(
            {"api.github.com", "*.githubusercontent.com"}
        )

    def test_nothing_declared_binds_nothing(self) -> None:
        assert normalize_allowed_hosts([]) == frozenset()

    @pytest.mark.parametrize(
        "host",
        [
            "",
            "com",
            "*.com",
            "*",
            "**.example.com",
            "api.*.example.com",
            "https://api.example.com",
            "api.example.com/v1",
            "api.example.com:443",
            "user@api.example.com",
            "api.example.com.",
            "-api.example.com",
            "api..example.com",
            "bücher.example",
            "a" * 64 + ".example.com",
            "a." * 130 + "com",
        ],
    )
    def test_anything_but_a_host_name_is_refused(self, host: str) -> None:
        with pytest.raises(ValueError, match="Invalid host name in allowed_hosts"):
            normalize_allowed_hosts([host])

    def test_punycode_spelling_of_an_internationalized_name_is_accepted(self) -> None:
        assert normalize_allowed_hosts(["xn--bcher-kva.example"]) == frozenset({"xn--bcher-kva.example"})

    def test_one_bad_entry_refuses_the_whole_list(self) -> None:
        with pytest.raises(ValueError, match="'com'"):
            normalize_allowed_hosts(["api.example.com", "com"])


class TestCredentialAllowedHosts:
    def test_google_workspace_is_bound_to_the_google_api_domain(self) -> None:
        assert credential_allowed_hosts(GOOGLE_WORKSPACE_ISSUER, {"token": "t"}) == frozenset({"*.googleapis.com"})

    @pytest.mark.parametrize(
        ("base_url", "hosts"),
        [
            ("https://api.x.ai/v1", {"api.x.ai"}),
            ("https://Proxy.Example.com:8443/v1", {"proxy.example.com"}),
            ("https://bücher.example/v1", {"xn--bcher-kva.example"}),
            ("https://api.x.ai./v1", {"api.x.ai"}),
            ("", set()),
            ("not a url", set()),
            ("https://[::1", set()),
            (None, set()),
            (42, set()),
        ],
    )
    def test_xai_is_bound_to_the_host_of_its_base_url(self, base_url: object, hosts: set[str]) -> None:
        assert credential_allowed_hosts(XAI_ISSUER, {"base_url": base_url}) == frozenset(hosts)

    def test_xai_without_a_base_url_is_bound_to_nothing(self) -> None:
        assert credential_allowed_hosts(XAI_ISSUER, {}) == frozenset()

    @pytest.mark.parametrize(
        ("channel", "hosts"),
        [
            ("feishu", {"open.feishu.cn", "open.larksuite.com"}),
            ("dingtalk", {"api.dingtalk.com", "oapi.dingtalk.com"}),
        ],
    )
    def test_channel_platforms_are_bound_to_their_api_hosts(self, channel: str, hosts: set[str]) -> None:
        assert credential_allowed_hosts(channel, {}) == frozenset(hosts)

    @pytest.mark.parametrize("issuer", ["github", "jira", "custom_service", "onebot"])
    def test_an_issuer_nobody_bound_is_bound_to_nothing(self, issuer: str) -> None:
        assert credential_allowed_hosts(issuer, {"token": "t", "scope": "repo"}) == frozenset()

    def test_hosts_a_person_declared_bind_a_token_they_saved(self) -> None:
        entry = {"token": "t", "allowed_hosts": ["API.github.com", "uploads.github.com"]}

        assert credential_allowed_hosts("github", entry) == frozenset({"api.github.com", "uploads.github.com"})

    def test_declared_hosts_add_to_the_hosts_the_server_owns(self) -> None:
        entry = {"token": "t", "allowed_hosts": ["storage.example.com"]}

        assert credential_allowed_hosts(GOOGLE_WORKSPACE_ISSUER, entry) == frozenset({"*.googleapis.com", "storage.example.com"})

    @pytest.mark.parametrize(
        "declared",
        ["api.github.com", ["api.github.com", "com"], ["api.github.com", ""], {"host": "api.github.com"}, 7],
        ids=["string", "one-invalid-entry", "empty-entry", "mapping", "number"],
    )
    def test_an_unreadable_declaration_binds_nothing(self, declared: object) -> None:
        assert credential_allowed_hosts("github", {"token": "t", "allowed_hosts": declared}) == frozenset()
