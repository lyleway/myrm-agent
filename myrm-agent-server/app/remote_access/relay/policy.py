"""What a phone may ask of this daemon through the relay, and which headers cross in either direction.

[INPUT]
- app.remote_access.mobile_gate (POS: path predicates of the mobile control surface)
- app.remote_access.e2ee (POS: header names)
- app.remote_access.trust_zone (POS: the relay marker header)
- app.remote_access.relay.protocol (POS: OpenRequest)

[OUTPUT]
- admit(request): None when the request may be forwarded, else the reason it may not
- upstream_headers(request, ingress): the headers the local WebUI is called with
- downstream_headers(headers): the response headers the phone is sent
- Ingress: the public identity the relay presents (host and scheme)

[POS]
The relay is a courier this daemon does not trust: it may be run by someone else, and a phone behind it is unknown
until its pairing token is checked. Every rule is therefore enforced here, on the daemon, not by asking the relay to
filter. A request must be one of the pages and assets the mobile surface loads (GET/HEAD) or a call to the mobile
control API, which must arrive sealed (``X-E2EE-Session``) except the handshake that creates the session.
The pairing token never travels in a URL on this path, and the owner's own settings (tunnel, relay, tailscale) are out
of reach. The request headers are an allowlist: forwarding headers like ``X-Forwarded-For`` would let a phone pose as
a local client.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import parse_qsl, unquote

from app.remote_access.e2ee import E2EE_SESSION_HEADER
from app.remote_access.mobile_gate import (
    is_e2ee_bootstrap_path,
    is_mobile_remote_api_path,
    is_mobile_remote_pairing_path,
    mobile_path_method_allowed,
)
from app.remote_access.relay.protocol import Headers, OpenRequest
from app.remote_access.trust_zone import RELAY_INGRESS_HEADER, RELAY_INGRESS_VALUE

_MAX_TARGET_BYTES = 8192
_PAGE_METHODS = frozenset({"GET", "HEAD"})
_API_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"})
_PAGE_PATHS = frozenset({"/mobile", "/manifest.json", "/theme-init.js", "/sw.js", "/api/i18n/deferred"})
_PAGE_PREFIXES = ("/mobile/", "/assets/", "/icons/", "/brand/")
_FAVICON = re.compile(r"^/favicon(?:-\d+)?\.(?:ico|png)$")
# The owner's settings: a paired phone must not be able to switch the ways this desktop is reachable.
_OWNER_ONLY_PREFIXES = (
    "/api/v1/remote-access/tunnel/",
    "/api/v1/remote-access/tailscale/",
    "/api/v1/remote-access/relay",
)
_FORBIDDEN_PATH_CHARS = re.compile(r"[\x00-\x20\x7f\\#]")
_ENCODED_SEPARATORS = re.compile(r"%(?:2f|5c|25|00)", re.IGNORECASE)
_BAD_PERCENT = re.compile(r"%(?![0-9A-Fa-f]{2})")

_REQUEST_HEADERS = frozenset(
    {
        "accept",
        "accept-encoding",
        "accept-language",
        "cache-control",
        "content-length",
        "content-type",
        "if-match",
        "if-modified-since",
        "if-none-match",
        "if-range",
        "if-unmodified-since",
        "origin",
        "pragma",
        "range",
        "user-agent",
    }
)
_REQUEST_HEADER_PREFIXES = ("x-e2ee-",)
_HEADER_NAME = re.compile(r"[a-z0-9-]{1,64}")
_LOCALE_COOKIE = "MYRM_LOCALE"

_HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
_HIDDEN_RESPONSE_HEADERS = frozenset({"server", "x-powered-by"})


@dataclass(frozen=True, slots=True)
class Ingress:
    """The address phones know this desktop by: what the local WebUI is told the request was addressed to."""

    host: str
    scheme: str


def _split_target(target: str) -> tuple[str, str] | None:
    """The path and the query of a request target the relay may carry, or None for anything unusual."""
    if len(target.encode("utf-8", "surrogatepass")) > _MAX_TARGET_BYTES or not target.isascii():
        return None
    if not target.startswith("/") or _FORBIDDEN_PATH_CHARS.search(target):
        return None
    path, _, query = target.partition("?")
    # Encoded separators and encoded percent signs change meaning at each decoding layer a server may apply.
    if _BAD_PERCENT.search(path) or _ENCODED_SEPARATORS.search(path):
        return None
    decoded = unquote(path)
    if "//" in decoded or any(segment in {".", ".."} for segment in decoded.split("/")):
        return None
    return decoded, query


def _is_page(path: str) -> bool:
    return path in _PAGE_PATHS or path.startswith(_PAGE_PREFIXES) or _FAVICON.match(path) is not None


def _is_api(path: str) -> bool:
    if path.startswith(_OWNER_ONLY_PREFIXES):
        return False
    return is_mobile_remote_api_path(path) or is_e2ee_bootstrap_path(path) or is_mobile_remote_pairing_path(path)


def _carries_pair_token(query: str) -> bool:
    return any(key.lower() == "pair" for key, _ in parse_qsl(query, keep_blank_values=True))


def admit(request: OpenRequest) -> str | None:
    """None when the request may be forwarded, else why it may not (English, for logs and the relay's reset)."""
    parts = _split_target(request.target)
    if parts is None:
        return "Request target is not allowed"
    path, query = parts
    if _carries_pair_token(query):
        return "A pairing token must not be sent in a URL through the relay"
    method = request.method.upper()
    if _is_api(path):
        if method not in _API_METHODS or not mobile_path_method_allowed(path, method):
            return "Method not allowed"
        sealed = any(name.lower() == E2EE_SESSION_HEADER.lower() and value.strip() for name, value in request.headers)
        if not sealed and not is_e2ee_bootstrap_path(path):
            return "API calls through the relay must be end-to-end encrypted"
        return None
    if _is_page(path):
        return None if method in _PAGE_METHODS else "Method not allowed"
    return "Path is not available through the relay"


def _wire_safe(value: str) -> bool:
    """Whether a header value can go on the wire as is: plain ASCII, nothing that ends a header line."""
    return value.isascii() and "\r" not in value and "\n" not in value and "\0" not in value


def _client_address(peer: str) -> str | None:
    """The relay's report of the phone's address when it is one: the relay is not trusted to say anything else."""
    try:
        return str(ipaddress.ip_address(peer))
    except ValueError:
        return None


def _locale_cookie(value: str) -> str | None:
    for part in value.split(";"):
        name, _, content = part.strip().partition("=")
        if name == _LOCALE_COOKIE and content and re.fullmatch(r"[A-Za-z0-9_-]{1,16}", content):
            return f"{_LOCALE_COOKIE}={content}"
    return None


def upstream_headers(request: OpenRequest, ingress: Ingress) -> Headers:
    """The headers the local WebUI is called with: the phone's allowlisted ones plus this daemon's own account of it."""
    headers: Headers = []
    for name, value in request.headers:
        lowered = name.lower()
        if not _wire_safe(value) or _HEADER_NAME.fullmatch(lowered) is None:
            continue
        if lowered == "cookie":
            locale = _locale_cookie(value)
            if locale:
                headers.append(("cookie", locale))
        elif lowered in _REQUEST_HEADERS or lowered.startswith(_REQUEST_HEADER_PREFIXES):
            headers.append((lowered, value))
    # A phone that sent no Accept-Encoding gets identity: the HTTP client would otherwise ask for compression the
    # phone never offered, and the body passes through undecoded.
    if not any(name == "accept-encoding" for name, _ in headers):
        headers.append(("accept-encoding", "identity"))
    headers.extend(
        [
            ("host", ingress.host),
            ("x-forwarded-host", ingress.host),
            ("x-forwarded-proto", ingress.scheme),
            (RELAY_INGRESS_HEADER, RELAY_INGRESS_VALUE),
        ]
    )
    address = _client_address(request.peer)
    if address is not None:
        headers.append(("x-forwarded-for", address))
    return headers


def downstream_headers(headers: Iterable[tuple[str, str]]) -> Headers:
    """The response headers the phone is sent: no connection state, no server banner, and only the locale cookie."""
    kept: Headers = []
    for name, value in headers:
        lowered = name.lower()
        if lowered in _HOP_BY_HOP or lowered in _HIDDEN_RESPONSE_HEADERS:
            continue
        if lowered == "set-cookie" and not value.lstrip().startswith(f"{_LOCALE_COOKIE}="):
            continue
        kept.append((lowered, value))
    return kept
