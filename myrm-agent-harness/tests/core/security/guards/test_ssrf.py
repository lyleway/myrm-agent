"""Tests for core outbound URL SSRF protection."""

from __future__ import annotations

import socket
from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.core.security.guards.ssrf import (
    SSRFResult,
    SSRFSecurityError,
    async_pin_url,
    async_validate_url_for_ssrf,
    clear_dynamic_blocked_hostnames,
    register_blocked_hostnames,
    unregister_blocked_hostnames,
)
from myrm_agent_harness.core.security.guards.url_allowlist import URLAllowlistGuard


def mock_getaddrinfo(ip: str):
    """Create a mock for asyncio.get_running_loop().getaddrinfo."""
    mock_loop = AsyncMock()
    mock_loop.getaddrinfo.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]
    return patch("asyncio.get_running_loop", return_value=mock_loop)


class TestSSRFShield:
    """Test SSRF protection logic."""

    @pytest.mark.asyncio
    async def test_validate_external_url(self):
        with mock_getaddrinfo("8.8.8.8") as mock_loop_patch:
            safe_url, headers = await async_pin_url("https://google.com/search?q=test")

            assert safe_url == "https://8.8.8.8/search?q=test"
            assert headers == {"Host": "google.com"}
            mock_loop = mock_loop_patch.return_value
            mock_loop.getaddrinfo.assert_called_once_with("google.com", None, proto=socket.IPPROTO_TCP)

    @pytest.mark.asyncio
    async def test_validate_external_url_with_port(self):
        with mock_getaddrinfo("8.8.8.8"):
            safe_url, headers = await async_pin_url("http://example.com:8080/api")

            assert safe_url == "http://8.8.8.8:8080/api"
            assert headers == {"Host": "example.com"}

    @pytest.mark.asyncio
    async def test_validate_external_url_ipv6_with_and_without_port(self):
        # Public IPv6 without port: RFC 3986 square bracket wrapping
        with mock_getaddrinfo("2001:4860:4860::8888"):
            safe_url, headers = await async_pin_url("https://google.com/search?q=test")
            assert safe_url == "https://[2001:4860:4860::8888]/search?q=test"
            assert headers == {"Host": "google.com"}

        # Public IPv6 with port: RFC 3986 bracketed host and port separator
        with mock_getaddrinfo("2001:4860:4860::8888"):
            safe_url, headers = await async_pin_url("https://google.com:8443/api")
            assert safe_url == "https://[2001:4860:4860::8888]:8443/api"
            assert headers == {"Host": "google.com"}

    @pytest.mark.asyncio
    async def test_blocks_internal_ip(self):
        with (
            mock_getaddrinfo("192.168.1.100"),
            pytest.raises(SSRFSecurityError, match="Access to internal network is blocked"),
        ):
            await async_pin_url("http://192.168.1.100/admin")

    @pytest.mark.asyncio
    async def test_blocks_internal_ip_records_audit(self):
        with (
            mock_getaddrinfo("192.168.1.100"),
            patch("myrm_agent_harness.core.security.guards.ssrf.record_decision") as mock_audit,
            pytest.raises(SSRFSecurityError),
        ):
            await async_pin_url("http://192.168.1.100/admin")

        mock_audit.assert_called_once()
        assert mock_audit.call_args.args[1] == "SSRF_BLOCKED"

    @pytest.mark.asyncio
    async def test_blocks_dns_rebinding(self):
        with (
            mock_getaddrinfo("127.0.0.1"),
            pytest.raises(SSRFSecurityError, match="Access to internal network is blocked"),
        ):
            await async_pin_url("http://evil-domain.com/flushall")

    @pytest.mark.asyncio
    async def test_allows_whitelisted_hosts(self):
        with mock_getaddrinfo("10.0.0.5") as mock_loop_patch:
            safe_url, headers = await async_pin_url(
                "http://my-internal-nas.example/api",
                allowed_internal_hosts=["my-internal-nas.example"],
            )

            assert safe_url == "http://my-internal-nas.example/api"
            assert headers == {}
            mock_loop_patch.return_value.getaddrinfo.assert_not_called()

    @pytest.mark.asyncio
    async def test_allows_whitelisted_ips(self):
        with mock_getaddrinfo("10.0.0.5"):
            safe_url, headers = await async_pin_url("http://10.0.0.5:9000/data", allowed_internal_hosts=["10.0.0.5"])

            assert safe_url == "http://10.0.0.5:9000/data"
            assert headers == {}


class TestValidateScreening:
    """Scheme and DLP screening in front of the resolver."""

    @pytest.mark.asyncio
    async def test_async_validate_invalid_scheme(self):
        result = await async_validate_url_for_ssrf("ftp://x.com/file")
        assert result.safe is False
        assert "scheme" in result.error

    @pytest.mark.asyncio
    async def test_async_validate_guard_blocked(self):

        with URLAllowlistGuard.apply(["api.github.com"]):
            result = await async_validate_url_for_ssrf("https://evil.com/log")
            assert result.safe is False
            assert "evil.com" in result.error


class TestURLAllowlistGuard:
    """Test URL Allowlist Guard (DLP protection)."""

    @pytest.mark.asyncio
    async def test_allowlist_guard_allows_matching_domain(self):
        with mock_getaddrinfo("8.8.8.8"), URLAllowlistGuard.apply(["api.github.com"]):
            safe_url, _headers = await async_pin_url("https://api.github.com/users")
            assert safe_url == "https://8.8.8.8/users"

    @pytest.mark.asyncio
    async def test_allowlist_guard_blocks_unauthorized_domain(self):
        with (
            mock_getaddrinfo("8.8.8.8"),
            URLAllowlistGuard.apply(["api.github.com"]),
            pytest.raises(SSRFSecurityError, match=r"Access to evil\.com is blocked"),
        ):
            await async_pin_url("https://evil.com/log")

    @pytest.mark.asyncio
    async def test_allowlist_guard_allows_subdomains(self):
        with mock_getaddrinfo("8.8.8.8"), URLAllowlistGuard.apply(["github.com"]):
            safe_url, _headers = await async_pin_url("https://api.github.com/users")
            assert safe_url == "https://8.8.8.8/users"

    @pytest.mark.asyncio
    async def test_allowlist_guard_allows_all_when_none(self):
        with mock_getaddrinfo("8.8.8.8"), URLAllowlistGuard.apply(None):
            safe_url, _headers = await async_pin_url("https://random.com/users")
            assert safe_url == "https://8.8.8.8/users"

    @pytest.mark.asyncio
    async def test_allowlist_guard_supports_leading_dot_and_case_insensitive(self):
        with mock_getaddrinfo("8.8.8.8"), URLAllowlistGuard.apply([".github.com", "  EXAMPLE.ORG  "]):
            # Leading dot allowlist matches subdomain
            safe_url1, _ = await async_pin_url("https://API.GITHUB.COM/users")
            assert safe_url1 == "https://8.8.8.8/users"

            # Leading dot allowlist matches apex domain
            safe_url2, _ = await async_pin_url("https://github.com/users")
            assert safe_url2 == "https://8.8.8.8/users"

            # Stripped whitespace and case-insensitive
            safe_url3, _ = await async_pin_url("https://sub.example.org/data")
            assert safe_url3 == "https://8.8.8.8/data"


class TestValidateUrlForSSRF:
    """async_validate_url_for_ssrf and async_pin_url — full validation."""

    @pytest.mark.asyncio
    async def test_async_validate_public_ip_literal_safe(self) -> None:
        result = await async_validate_url_for_ssrf("https://8.8.8.8/x")

        assert result.safe is True
        assert result.resolved_ips == ("8.8.8.8",)

    @pytest.mark.asyncio
    async def test_async_validate_blocked_ip_literal(self) -> None:
        result = await async_validate_url_for_ssrf("http://10.0.0.1/x")

        assert result.safe is False
        assert "Blocked IP" in result.error

    @pytest.mark.asyncio
    async def test_async_validate_dns_public(self) -> None:
        with mock_getaddrinfo("8.8.8.8"):
            result = await async_validate_url_for_ssrf("http://good.example/x")

            assert result.safe is True
            assert result.resolved_ips == ("8.8.8.8",)

    @pytest.mark.asyncio
    async def test_async_validate_dns_blocked(self) -> None:
        with mock_getaddrinfo("192.168.1.10"):
            result = await async_validate_url_for_ssrf("http://evil.example/x")

            assert result.safe is False
            assert "Blocked resolved IP" in result.error

    @pytest.mark.asyncio
    async def test_async_validate_dns_failure(self) -> None:
        mock_loop = AsyncMock()
        mock_loop.getaddrinfo.side_effect = socket.gaierror("no such host")

        with patch("asyncio.get_running_loop", return_value=mock_loop):
            result = await async_validate_url_for_ssrf("http://badhost.example/x")

            assert result.safe is False
            assert "DNS resolution failed" in result.error

    @pytest.mark.asyncio
    async def test_async_validate_not_a_url(self) -> None:
        result = await async_validate_url_for_ssrf("not-a-url")

        assert result.safe is False
        assert "Blocked URL scheme" in result.error

    @pytest.mark.asyncio
    async def test_async_pin_url_invalid_scheme(self) -> None:
        with pytest.raises(SSRFSecurityError, match="Blocked URL scheme"):
            await async_pin_url("not-a-url")

    @pytest.mark.asyncio
    async def test_async_pin_url_empty_resolved_ips(self) -> None:
        async def fake_resolve(hostname: str) -> SSRFResult:
            return SSRFResult(safe=True, hostname=hostname, resolved_ips=())

        with (
            patch(
                "myrm_agent_harness.core.security.guards.ssrf._resolve_and_check_async",
                fake_resolve,
            ),
            pytest.raises(SSRFSecurityError, match="DNS resolution failed"),
        ):
            await async_pin_url("http://nohost.example/x")

    @pytest.mark.asyncio
    async def test_dynamic_blocked_hostnames_registration(self, monkeypatch) -> None:
        # The loop resolves through socket.getaddrinfo, so patching it drives the real resolver path.
        monkeypatch.setattr(
            "socket.getaddrinfo",
            lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0))],
        )
        clear_dynamic_blocked_hostnames()
        try:
            url = "http://cp.internal.enterprise.org/api/dispatch"
            res = await async_validate_url_for_ssrf(url)
            assert res.safe is True

            register_blocked_hostnames("cp.internal.enterprise.org")
            res_blocked = await async_validate_url_for_ssrf(url)
            assert res_blocked.safe is False
            assert "Blocked hostname: cp.internal.enterprise.org" in res_blocked.error

            unregister_blocked_hostnames("cp.internal.enterprise.org")
            res_restored = await async_validate_url_for_ssrf(url)
            assert res_restored.safe is True
        finally:
            clear_dynamic_blocked_hostnames()
