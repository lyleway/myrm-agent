"""Tests for core.security.guards.ssrf — SSRF protection."""

from __future__ import annotations

import socket
from unittest.mock import patch

import pytest

from myrm_agent_harness.core.security.guards.ssrf import SSRFResult, async_validate_url_for_ssrf
from myrm_agent_harness.utils.url_utils import is_blocked_ip

_PUBLIC = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]


def _answers(*addresses: str):
    """``socket.getaddrinfo`` answering every name with the given addresses (the loop resolves through it)."""
    return patch(
        "socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, 0)) for a in addresses]
    )


class TestIsBlockedIp:
    # --- RFC 1918 Private ---
    def test_loopback_v4(self) -> None:
        assert is_blocked_ip("127.0.0.1") is True

    def test_private_10(self) -> None:
        assert is_blocked_ip("10.0.0.1") is True

    def test_private_172(self) -> None:
        assert is_blocked_ip("172.16.0.1") is True

    def test_private_192(self) -> None:
        assert is_blocked_ip("192.168.1.1") is True

    def test_link_local(self) -> None:
        assert is_blocked_ip("169.254.1.1") is True

    def test_loopback_v6(self) -> None:
        assert is_blocked_ip("::1") is True

    def test_public_ip(self) -> None:
        assert is_blocked_ip("8.8.8.8") is False

    def test_public_ip_v6(self) -> None:
        assert is_blocked_ip("2001:4860:4860::8888") is False

    def test_unparseable_blocks(self) -> None:
        assert is_blocked_ip("not-an-ip") is True

    def test_zero_network(self) -> None:
        assert is_blocked_ip("0.0.0.1") is True

    # --- CGNAT (RFC 6598) ---
    def test_cgnat_blocked(self) -> None:
        assert is_blocked_ip("100.64.0.1") is True

    def test_cgnat_upper_blocked(self) -> None:
        assert is_blocked_ip("100.127.255.254") is True

    # --- TEST-NET (RFC 5737) ---
    def test_test_net_1(self) -> None:
        assert is_blocked_ip("192.0.2.1") is True

    def test_test_net_2(self) -> None:
        assert is_blocked_ip("198.51.100.1") is True

    def test_test_net_3(self) -> None:
        assert is_blocked_ip("203.0.113.1") is True

    # --- Reserved (RFC 6890) ---
    def test_reserved_240(self) -> None:
        assert is_blocked_ip("240.0.0.1") is True

    # --- Multicast ---
    def test_multicast_v4(self) -> None:
        assert is_blocked_ip("224.0.0.1") is True

    def test_multicast_v6(self) -> None:
        assert is_blocked_ip("ff02::1") is True

    # --- Unspecified ---
    def test_unspecified_v4(self) -> None:
        assert is_blocked_ip("0.0.0.0") is True  # noqa: S104  # IP string assertion, not a bind

    def test_unspecified_v6(self) -> None:
        assert is_blocked_ip("::") is True

    # --- Fake-IP Proxy Exemption (198.18.0.0/15) ---
    def test_fake_ip_allowed(self) -> None:
        assert is_blocked_ip("198.18.0.1") is False

    def test_fake_ip_upper_allowed(self) -> None:
        assert is_blocked_ip("198.19.255.254") is False

    # --- IPv6 Private ---
    def test_unique_local_v6(self) -> None:
        assert is_blocked_ip("fc00::1") is True

    def test_link_local_v6(self) -> None:
        assert is_blocked_ip("fe80::1") is True

    # --- IPv4-mapped IPv6 ---
    def test_ipv4_mapped_cgnat(self) -> None:
        assert is_blocked_ip("::ffff:100.64.0.1") is True

    def test_ipv4_mapped_public(self) -> None:
        assert is_blocked_ip("::ffff:8.8.8.8") is False


class TestUrlPolicy:
    """Scheme, host and address-literal rules of the one async validator."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "url",
        [
            "https://example.com/path",
            "http://example.com",
            "https://api.openai.com/v1/chat",
            "http://198.18.0.1/proxy",  # fake-IP proxy range is exempt
        ],
    )
    async def test_public_targets_are_safe(self, url: str) -> None:
        with patch("socket.getaddrinfo", return_value=_PUBLIC):
            assert (await async_validate_url_for_ssrf(url)).safe is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize("url", ["ftp://example.com", "file:///etc/passwd", "javascript:alert(1)"])
    async def test_scheme_outside_the_allowlist_is_blocked(self, url: str) -> None:
        result = await async_validate_url_for_ssrf(url)
        assert result.safe is False
        assert "scheme" in result.error.lower()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "url",
        [
            "http://192.168.1.1/admin",
            "http://127.0.0.1:8080",
            "http://100.64.0.1/admin",  # CGNAT
            "http://224.0.0.1/",  # multicast
            "http://240.0.0.1/",  # reserved
        ],
    )
    async def test_non_public_address_literals_are_blocked(self, url: str) -> None:
        result = await async_validate_url_for_ssrf(url)
        assert result.safe is False
        assert "non-public" in result.error

    @pytest.mark.asyncio
    async def test_missing_hostname_is_blocked(self) -> None:
        result = await async_validate_url_for_ssrf("http://")
        assert result.safe is False
        assert "hostname" in result.error.lower()

    @pytest.mark.asyncio
    async def test_malformed_url_is_judged_not_raised(self) -> None:
        assert isinstance(await async_validate_url_for_ssrf("http://[invalid"), SSRFResult)


class TestResolution:
    """What the validator makes of the addresses a name resolves to."""

    @pytest.mark.asyncio
    async def test_dns_failure_is_blocked(self) -> None:
        with patch("socket.getaddrinfo", side_effect=socket.gaierror("mock DNS failure")):
            result = await async_validate_url_for_ssrf("https://nonexistent.invalid")
        assert result.safe is False
        assert "dns" in result.error.lower()

    @pytest.mark.asyncio
    async def test_public_resolution_is_safe_and_keeps_every_address(self) -> None:
        with _answers("93.184.216.34", "1.1.1.1"):
            result = await async_validate_url_for_ssrf("https://example.com")
        assert result.safe is True
        assert result.resolved_ips == ("93.184.216.34", "1.1.1.1")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("address", ["192.168.1.1", "100.64.0.1"])
    async def test_a_name_resolving_to_a_non_public_address_is_blocked(self, address: str) -> None:
        with _answers(address):
            result = await async_validate_url_for_ssrf("https://evil.com")
        assert result.safe is False
        assert "Blocked resolved IP" in result.error

    @pytest.mark.asyncio
    async def test_one_non_public_answer_among_public_ones_blocks_the_name(self) -> None:
        with _answers("93.184.216.34", "10.0.0.7"):
            assert (await async_validate_url_for_ssrf("https://mixed.example.com")).safe is False

    @pytest.mark.asyncio
    async def test_fake_ip_resolution_is_allowed(self) -> None:
        with _answers("198.18.0.1"):
            assert (await async_validate_url_for_ssrf("https://proxy-domain.com")).safe is True
