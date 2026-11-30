"""Live integration tests for SSRF protection on the real DNS path.

Key-path validation is unmocked: real DNS resolution, real private-IP range
checks, real FetchEngine crawl entry guards. No curl_cffi-dependent fetch is
performed, so the suite is safe with or without the ``[web]`` extra.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.integration

from myrm_agent_harness.core.security.guards.ssrf import (
    SSRFSecurityError,
    async_pin_url,
    async_validate_url_for_ssrf,
    clear_dynamic_blocked_hostnames,
    register_blocked_hostnames,
)
from myrm_agent_harness.toolkits.web_fetch.engine import FetchEngine


class TestAsyncValidateRealDns:
    @pytest.mark.asyncio
    async def test_async_public_url_safe(self) -> None:
        result = await async_validate_url_for_ssrf("https://example.com/path?q=1")
        assert result.safe is True
        assert result.resolved_ips, "public hostname must resolve to real IPs"

    @pytest.mark.asyncio
    async def test_async_private_ip_blocked(self) -> None:
        for url in (
            "http://127.0.0.1/",
            "http://10.0.0.1/",
            "http://192.168.1.1/x",
            "http://169.254.169.254/latest/meta-data/",
        ):
            result = await async_validate_url_for_ssrf(url)
            assert result.safe is False, f"{url} must be blocked"

    @pytest.mark.asyncio
    async def test_invalid_scheme_blocked(self) -> None:
        assert (await async_validate_url_for_ssrf("ftp://example.com/file")).safe is False
        assert (await async_validate_url_for_ssrf("file:///etc/passwd")).safe is False

    @pytest.mark.asyncio
    async def test_pin_url_returns_pinned_ip_and_host(self) -> None:
        safe_url, headers = await async_pin_url("https://example.com/path")
        assert headers["Host"] == "example.com"
        assert "example.com" not in safe_url
        assert safe_url.startswith("https://")

    @pytest.mark.asyncio
    async def test_pin_url_blocks_private(self) -> None:
        with pytest.raises(SSRFSecurityError):
            await async_pin_url("http://169.254.169.254/latest/meta-data/")


class TestLocalhostRealDns:
    @pytest.mark.asyncio
    async def test_localhost_is_blocked(self) -> None:
        result = await async_validate_url_for_ssrf("http://localhost/")
        assert result.safe is False


class TestFetchEngineCrawlRealGuards:
    @pytest.mark.asyncio
    async def test_crawl_blocks_private_ip_before_any_fetch(self) -> None:
        engine = FetchEngine()
        try:
            doc = await engine.crawl("http://127.0.0.1/admin")
            assert doc is None
        finally:
            await engine.shutdown()

    @pytest.mark.asyncio
    async def test_dynamic_hostnames_live_dns_block(self) -> None:
        clear_dynamic_blocked_hostnames()
        try:
            # example.com is a public valid URL
            assert (await async_validate_url_for_ssrf("https://example.com/api")).safe is True

            register_blocked_hostnames("example.com")
            blocked = await async_validate_url_for_ssrf("https://example.com/api")
            assert blocked.safe is False
            assert "Blocked hostname: example.com" in blocked.error
        finally:
            clear_dynamic_blocked_hostnames()
