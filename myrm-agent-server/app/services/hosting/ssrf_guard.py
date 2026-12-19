"""SSRF guard for http_webhook outbound requests.

[POS] Block private-network and metadata endpoints before webhook deploy callbacks, and pin each delivery to the address that passed.

[INPUT]
- socket (POS: DNS resolution for the config-time check)
- myrm_agent_harness.core.security.guards.ssrf::async_pin_url, SSRFSecurityError (POS: the shared resolver; vets the host name and every address it resolves to, and hands back the address to dial)
- myrm_agent_harness.utils.url_utils::is_blocked_ip (POS: the framework's single IP blocklist; lets the 198.18.0.0/15 range fake-IP proxies hand out for public names through)

[OUTPUT]
- validate_webhook_url: config-time check that a webhook URL is acceptable for server-side egress, raising SSRFValidationError on disallowed host/IP targets
- pin_webhook_target: delivery-time check that also returns the vetted address to dial, so a name that resolves to a public address now and an internal one at connect time (DNS rebinding) never reaches the internal host
- PinnedWebhookTarget: the URL, headers and TLS server name of one pinned request
- SSRFValidationError: raised when a webhook URL fails SSRF validation
"""

from __future__ import annotations

import socket
from dataclasses import dataclass
from urllib.parse import urlparse, urlunparse

from myrm_agent_harness.core.security.guards.ssrf import SSRFSecurityError, async_pin_url
from myrm_agent_harness.utils.url_utils import is_blocked_ip


class SSRFValidationError(ValueError):
    """Raised when a webhook URL fails SSRF validation."""


@dataclass(frozen=True, slots=True)
class PinnedWebhookTarget:
    """One webhook request aimed at the vetted address; the host name stays in ``Host`` and in the TLS handshake."""

    request_url: str
    headers: dict[str, str]
    extensions: dict[str, str]


def _checked_url(url: str, *, allow_http: bool) -> tuple[str, str]:
    """Scheme, plain-http policy and host-literal checks both entry points share; returns the stripped URL and its host."""
    stripped = url.strip()
    parsed = urlparse(stripped)
    if parsed.scheme not in ("https", "http"):
        raise SSRFValidationError("Webhook URL must use http or https.")
    if parsed.scheme == "http" and not allow_http:
        raise SSRFValidationError("HTTP webhooks are disabled. Use HTTPS or enable allow_http in target config.")
    host = parsed.hostname
    if not host:
        raise SSRFValidationError("Webhook URL must include a hostname.")
    if host.lower() in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}:
        raise SSRFValidationError("Localhost webhook URLs are not allowed.")
    return stripped, host


def validate_webhook_url(url: str, *, allow_http: bool = False) -> str:
    """Validate webhook URL is safe for server-side egress (the check a saved target gets; it pins nothing)."""
    safe_url, host = _checked_url(url, allow_http=allow_http)
    try:
        addr_infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise SSRFValidationError(f"Cannot resolve webhook host: {host}") from exc
    for info in addr_infos:
        ip_str = str(info[4][0])
        if is_blocked_ip(ip_str):
            raise SSRFValidationError(f"Webhook URL resolves to blocked address: {ip_str}")
    return safe_url


async def pin_webhook_target(url: str, *, allow_http: bool = False) -> PinnedWebhookTarget:
    """Validate ``url`` for delivery and return the request aimed at the address that passed.

    The check and the connection share one resolution: the client dials the vetted address, so the name cannot
    resolve to something else in between.
    """
    safe_url, hostname = _checked_url(url, allow_http=allow_http)
    try:
        pinned_url, _ = await async_pin_url(safe_url)
    except SSRFSecurityError as exc:
        raise SSRFValidationError(str(exc)) from exc

    parsed = urlparse(safe_url)
    # The pinned URL carries the address only; credentials in the original URL (basic auth) go with it.
    userinfo = parsed.netloc.rpartition("@")[0]
    if userinfo:
        pinned = urlparse(pinned_url)
        pinned_url = urlunparse(pinned._replace(netloc=f"{userinfo}@{pinned.netloc}"))

    host_header = f"[{hostname}]" if ":" in hostname else hostname
    if parsed.port:
        host_header = f"{host_header}:{parsed.port}"
    extensions = {"sni_hostname": hostname} if parsed.scheme == "https" else {}
    return PinnedWebhookTarget(request_url=pinned_url, headers={"Host": host_header}, extensions=extensions)
