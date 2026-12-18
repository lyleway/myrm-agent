"""HTTP redirect credential guard and Origin validation.

[INPUT]
- urllib.parse::urlparse (POS: standard library URL parsing)
- myrm_agent_harness.core.security.audit::record_decision (POS: security audit logging)

[OUTPUT]
- Origin / extract_origin: normalize and extract (scheme, host, port) tuples
- is_same_origin: evaluate whether two URLs share the same origin
- is_sensitive_header: check if a header name is a recognised credential (standard names or key pattern)
- strip_sensitive_headers_on_redirect: pure-function header filter for a redirect hop: every header within one origin,
  only the credential-free ones toward another
- InsecureRedirectSecurityError: raised on prohibited HTTP protocol downgrades
- create_mcp_redirect_guard_event_hooks: httpx/httpx2 client event hooks for MCP transports

[POS]
Outbound HTTP security module preventing credential leakage (Bearer tokens, API keys, Cookies, any custom secret)
when HTTP redirects cross origins or downgrade to plaintext HTTP.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlparse

from myrm_agent_harness.core.security.audit import record_decision

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    import httpx2

logger = logging.getLogger(__name__)

__all__ = [
    "InsecureRedirectSecurityError",
    "Origin",
    "create_mcp_redirect_guard_event_hooks",
    "extract_origin",
    "is_same_origin",
    "is_sensitive_header",
    "strip_sensitive_headers_on_redirect",
]

_DEFAULT_PORTS: dict[str, int] = {
    "http": 80,
    "https": 443,
    "ws": 80,
    "wss": 443,
}

_STANDARD_SENSITIVE_HEADERS: frozenset[str] = frozenset(
    {
        "authorization",
        "cookie",
        "set-cookie",
        "proxy-authorization",
        "x-csrf-token",
        "x-xsrf-token",
        "x-auth-token",
        "x-api-key",
        "apikey",
        "token",
        "secret",
    }
)

_SENSITIVE_KEY_PATTERN = re.compile(
    r"^(x[-_])?(api[-_]?key|auth[-_]?token|secret|access[-_]?token|bearer[-_]?token|private[-_]?key|session[-_]?token|client[-_]?secret)$",
    re.IGNORECASE,
)

# What a hop to another origin may carry: descriptions of the answer the caller wants, none of which says who is asking.
# Every other header stays behind there. A header that is not listed is not known to be free of credentials, and keeping
# a key that was one leaks it unseen while dropping a harmless header fails the request where it can be seen.
_CROSS_ORIGIN_SAFE_HEADERS: frozenset[str] = frozenset(
    {
        "accept",
        "accept-encoding",
        "accept-language",
        "cache-control",
        "content-type",
        "pragma",
        "range",
        "user-agent",
    }
)


@dataclass(frozen=True, slots=True)
class Origin:
    """Normalized RFC 6454 Web Origin representation."""

    scheme: str
    host: str
    port: int

    @property
    def is_secure(self) -> bool:
        """Check if origin uses TLS."""
        return self.scheme.lower() in ("https", "wss")


class InsecureRedirectSecurityError(PermissionError):
    """Raised when an HTTP redirect performs an insecure protocol downgrade or prohibited transfer."""


def extract_origin(url: str) -> Origin | None:
    """Extract normalized Origin (scheme, host, port) from a URL string."""
    try:
        parsed = urlparse(url)
        scheme = (parsed.scheme or "").strip().lower()
        host = (parsed.hostname or "").strip().lower()
        if not scheme or not host:
            return None
        port = parsed.port if parsed.port is not None else _DEFAULT_PORTS.get(scheme, 80)
        return Origin(scheme=scheme, host=host, port=port)
    except Exception:
        return None


def is_same_origin(from_url: str, to_url: str) -> bool:
    """Check if two URLs share the exact same Origin (scheme, host, port)."""
    origin_a = extract_origin(from_url)
    origin_b = extract_origin(to_url)
    if origin_a is None or origin_b is None:
        return False
    return origin_a.scheme == origin_b.scheme and origin_a.host == origin_b.host and origin_a.port == origin_b.port


def is_sensitive_header(header_name: str) -> bool:
    """Check whether a header name is a recognised credential: a standard name or one matching the key pattern."""
    norm = header_name.strip().lower()
    return norm in _STANDARD_SENSITIVE_HEADERS or bool(_SENSITIVE_KEY_PATTERN.match(norm))


def _describe_origin(origin: Origin | None) -> str:
    return "an unparsable origin" if origin is None else f"{origin.scheme}://{origin.host}:{origin.port}"


def strip_sensitive_headers_on_redirect(
    from_url: str,
    to_url: str,
    headers: dict[str, str],
    *,
    allow_insecure_downgrade: bool = False,
    tool_name: str = "http_redirect_guard",
) -> dict[str, str]:
    """Return the headers one redirect hop from ``from_url`` to ``to_url`` may carry.

    Rules:
    1. Same origin: every header stays.
    2. HTTPS -> HTTP: raise InsecureRedirectSecurityError while a recognised credential header (``is_sensitive_header``)
       is present, unless ``allow_insecure_downgrade``.
    3. Another origin, or one that cannot be told: only the credential-free headers of ``_CROSS_ORIGIN_SAFE_HEADERS``
       stay, whatever a credential header is called. Dropped names (never values) are logged and audited.

    ``from_url`` is the URL the response came from, so a chain judges every hop against the hop before it: a header
    that survived a hop within one origin is still dropped at the first hop that leaves it.
    """
    origin_from = extract_origin(from_url)
    origin_to = extract_origin(to_url)

    if origin_from is not None and origin_to is not None:
        if origin_from.is_secure and not origin_to.is_secure and any(is_sensitive_header(k) for k in headers):
            msg = f"Insecure protocol downgrade redirect from {from_url} to {to_url} with sensitive credentials"
            record_decision(
                tool_name=tool_name,
                decision="INSECURE_REDIRECT_BLOCKED",
                reason=msg,
            )
            if not allow_insecure_downgrade:
                raise InsecureRedirectSecurityError(msg)
        if origin_from == origin_to:
            return dict(headers)

    kept: dict[str, str] = {}
    dropped: list[str] = []
    for name, value in headers.items():
        if name.strip().lower() in _CROSS_ORIGIN_SAFE_HEADERS:
            kept[name] = value
        else:
            dropped.append(name)

    if dropped:
        reason = (
            f"Dropped headers {dropped} across cross-origin redirect: "
            f"{_describe_origin(origin_from)} -> {_describe_origin(origin_to)}"
        )
        logger.warning(reason)
        record_decision(
            tool_name=tool_name,
            decision="REDIRECT_HEADER_STRIPPED",
            reason=reason,
        )

    return kept


def create_mcp_redirect_guard_event_hooks(
    initial_url: str,
) -> dict[str, list[Callable[..., Awaitable[None]]]]:
    """Build httpx / httpx2 event_hooks to safeguard follow_redirects against credential leaks."""
    initial_origin = extract_origin(initial_url)

    async def _on_request(request: httpx.Request | httpx2.Request) -> None:
        target_origin = extract_origin(str(request.url))
        if initial_origin is None or target_origin is None:
            return

        # Check if this request has migrated across origins
        if (
            initial_origin.scheme != target_origin.scheme
            or initial_origin.host != target_origin.host
            or initial_origin.port != target_origin.port
        ):
            has_sensitive = any(is_sensitive_header(k) for k in request.headers)
            # Check for insecure downgrade
            if initial_origin.is_secure and not target_origin.is_secure and has_sensitive:
                msg = f"MCP Insecure protocol downgrade redirect blocked: {initial_url} -> {request.url}"
                record_decision(
                    tool_name="mcp_transport",
                    decision="INSECURE_REDIRECT_BLOCKED",
                    reason=msg,
                )
                raise InsecureRedirectSecurityError(msg)

            # Strip sensitive headers from the outgoing request
            for header_key in list(request.headers.keys()):
                if is_sensitive_header(header_key):
                    del request.headers[header_key]

    return {"request": [_on_request]}
