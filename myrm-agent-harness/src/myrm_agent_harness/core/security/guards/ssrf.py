"""Unified outbound URL SSRF protection for all Agent HTTP paths.

[INPUT]
- myrm_agent_harness.utils.url_utils::is_blocked_ip (POS: shared IP blocklist)
- myrm_agent_harness.utils.url_utils::validate_scheme_and_hostname (POS: scheme/hostname validation)
- myrm_agent_harness.core.security.guards.url_allowlist::URLAllowlistGuard (POS: skill DLP domain allowlist)
- myrm_agent_harness.core.security.audit::record_decision (POS: security decision audit trail)

[OUTPUT]
- SSRFResult: validation outcome with the resolved addresses
- SSRFSecurityError: raised on blocked URLs (re-exported from url_allowlist)
- async_validate_url_for_ssrf: full validation with non-blocking DNS
- async_vetted_addresses: the public addresses a URL's host resolves to, for clients that connect to them by name
- async_pin_url: DNS-pinned URL for HTTP clients; blocks emit SSRF_BLOCKED audit entries

[POS]
Single orchestration layer for outbound URL SSRF checks across toolkits and agent meta-tools.
The policy has one implementation, the async one: every outbound path already runs on an event loop, and a second
synchronous copy would have to be kept identical by hand. For HTTP fetch with redirect handling, consumers should use
`core.security.http.secure_fetch`.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
from dataclasses import dataclass
from urllib.parse import urlparse, urlunparse

from myrm_agent_harness.core.security.audit import record_decision
from myrm_agent_harness.core.security.guards.url_allowlist import (
    SSRFSecurityError,
    URLAllowlistGuard,
)
from myrm_agent_harness.utils.url_utils import (
    clear_dynamic_blocked_hostnames,
    is_blocked_ip,
    register_blocked_hostnames,
    unregister_blocked_hostnames,
    validate_scheme_and_hostname,
)

logger = logging.getLogger(__name__)

__all__ = [
    "SSRFResult",
    "SSRFSecurityError",
    "URLAllowlistGuard",
    "async_pin_url",
    "async_validate_url_for_ssrf",
    "async_vetted_addresses",
    "clear_dynamic_blocked_hostnames",
    "register_blocked_hostnames",
    "unregister_blocked_hostnames",
]


@dataclass(frozen=True, slots=True)
class SSRFResult:
    """SSRF validation outcome with resolved IPs for DNS pinning."""

    safe: bool
    error: str = ""
    hostname: str = ""
    resolved_ips: tuple[str, ...] = ()


async def _resolve_and_check_async(hostname: str) -> SSRFResult:
    try:
        addr = ipaddress.ip_address(hostname)
        if is_blocked_ip(addr):
            return SSRFResult(
                safe=False,
                error=f"Blocked IP: {addr} is a non-public IP address",
                hostname=hostname,
            )
        return SSRFResult(safe=True, hostname=hostname, resolved_ips=(hostname,))
    except ValueError:
        pass

    loop = asyncio.get_running_loop()
    try:
        resolved = await loop.getaddrinfo(hostname, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return SSRFResult(safe=False, error=f"DNS resolution failed: {hostname}", hostname=hostname)

    ips: list[str] = []
    for _, _, _, _, sockaddr in resolved:
        ip_str = str(sockaddr[0])
        if is_blocked_ip(ip_str):
            return SSRFResult(
                safe=False,
                error=f"Blocked resolved IP: {ip_str} is a non-public IP address (from {hostname})",
                hostname=hostname,
            )
        if ip_str not in ips:
            ips.append(ip_str)

    return SSRFResult(safe=True, hostname=hostname, resolved_ips=tuple(ips))


def _guard_hostname_or_error(hostname: str) -> SSRFResult | None:
    try:
        URLAllowlistGuard.check(hostname)
    except SSRFSecurityError as exc:
        return SSRFResult(safe=False, error=str(exc), hostname=hostname)
    return None


async def async_validate_url_for_ssrf(url: str) -> SSRFResult:
    """Validate URL against SSRF attacks (async, non-blocking DNS)."""
    hostname, error = validate_scheme_and_hostname(url)
    if hostname is None:
        return SSRFResult(safe=False, error=error)

    guard_result = _guard_hostname_or_error(hostname)
    if guard_result is not None:
        return guard_result

    return await _resolve_and_check_async(hostname)


async def _vet_host(url: str, allowed_internal_hosts: list[str] | None) -> tuple[str, tuple[str, ...]]:
    """Validate *url* and return its hostname with the addresses that hostname may be dialed at."""
    hostname, error = validate_scheme_and_hostname(url)
    if hostname is None:
        raise SSRFSecurityError(error)

    URLAllowlistGuard.check(hostname)

    if hostname in (allowed_internal_hosts or []):
        return hostname, ()

    result = await _resolve_and_check_async(hostname)
    if not result.safe:
        logger.warning("SSRF blocked request: %s — %s", url, result.error)
        record_decision("ssrf", "SSRF_BLOCKED", f"{url}: {result.error}")
        raise SSRFSecurityError(f"Access to internal network is blocked for security reasons. {result.error}")

    if not result.resolved_ips:
        raise SSRFSecurityError(f"DNS resolution failed for {hostname}")

    return hostname, result.resolved_ips


async def async_vetted_addresses(
    url: str,
    allowed_internal_hosts: list[str] | None = None,
) -> tuple[str, ...]:
    """Validate *url* and return the addresses its host resolves to, every one of them public.

    For a client that keeps the host name in the URL (so TLS checks the certificate against it) and is told to
    connect only to these addresses. A host listed in *allowed_internal_hosts* is not resolved and has none: ``()``.
    A host that is an IP literal is its own address.
    """
    _hostname, addresses = await _vet_host(url, allowed_internal_hosts)
    return addresses


async def async_pin_url(
    url: str,
    allowed_internal_hosts: list[str] | None = None,
) -> tuple[str, dict[str, str]]:
    """Validate URL and return a DNS-pinned safe URL plus Host header for HTTP clients."""
    hostname, addresses = await _vet_host(url, allowed_internal_hosts)
    if not addresses:
        return url, {}

    parsed = urlparse(url)
    ip_address = addresses[0]
    host_part = f"[{ip_address}]" if ":" in ip_address and not ip_address.startswith("[") else ip_address
    netloc = f"{host_part}:{parsed.port}" if parsed.port else host_part
    safe_url = urlunparse(parsed._replace(netloc=netloc))
    return safe_url, {"Host": hostname}
