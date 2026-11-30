"""Where phone traffic enters and leaves the relay: typed reads of ASGI scopes and headers made safe to cross.

[INPUT]
- myrm_agent_relay.auth (POS: device id pattern)
- myrm_agent_relay.pages (POS: the relay's own responses)

[OUTPUT]
- Scope, Message, Receive, Send, Headers: the ASGI shapes the relay uses
- ROUTING_COOKIE, MAX_HEADERS
- scope_text, scope_query, scope_headers, scope_client, first_header, request_target, routing_cookie
- forwarded_headers, response_headers: the header rules toward the desktop and toward the phone
- send_reply, reply_factory, ReplyFor: emitting the relay's own responses

[POS]
Every function is a pure read or rewrite of one request or one response head. The header rules are the relay's
trust boundary: a phone must not smuggle connection state or its routing cookie to the desktop, and a desktop must
not be able to split a response, set hop-by-hop state or move the phone to another device.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Awaitable, Callable, Mapping
from http.cookies import CookieError, SimpleCookie
from typing import Protocol
from urllib.parse import quote

from myrm_agent_relay.auth import DEVICE_ID_PATTERN
from myrm_agent_relay.pages import Failure, Reply, error_reply

Scope = Mapping[str, object]
Message = dict[str, object]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
Headers = list[tuple[str, str]]

ROUTING_COOKIE = "myrm_device"
MAX_HEADERS = 100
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
_HEADER_NAME = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")


def scope_text(scope: Scope, key: str) -> str:
    value = scope.get(key)
    return value if isinstance(value, str) else ""


def scope_query(scope: Scope) -> str:
    query = scope.get("query_string")
    return query.decode("latin-1") if isinstance(query, bytes) else ""


def scope_headers(scope: Scope) -> Headers:
    raw = scope.get("headers")
    pairs: Headers = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], bytes) and isinstance(item[1], bytes):
                pairs.append((item[0].decode("latin-1").lower(), item[1].decode("latin-1")))
    return pairs


def scope_client(scope: Scope) -> str:
    client = scope.get("client")
    if isinstance(client, (tuple, list)) and client and isinstance(client[0], str):
        return client[0]
    return "unknown"


def first_header(headers: Headers, name: str) -> str:
    return next((value for key, value in headers if key == name), "")


def request_target(scope: Scope) -> str | None:
    """The request target exactly as the phone sent it: sealed frames are bound to the path the desktop decodes."""
    raw = scope.get("raw_path")
    path = raw.decode("latin-1") if isinstance(raw, bytes) else quote(scope_text(scope, "path"))
    query = scope_query(scope)
    if query:
        path = f"{path}?{query}"
    if not path.startswith("/") or not path.isascii() or any(ord(char) < 0x21 for char in path):
        return None
    return path


def routing_cookie(headers: Headers) -> str | None:
    """The device id the browser's routing cookie names, when it is well formed."""
    jar: SimpleCookie = SimpleCookie()
    for name, value in headers:
        if name == "cookie":
            with contextlib.suppress(CookieError):
                jar.load(value)
    morsel = jar.get(ROUTING_COOKIE)
    if morsel is not None and DEVICE_ID_PATTERN.match(morsel.value):
        return morsel.value
    return None


def _without_routing_cookie(value: str) -> str:
    kept = [
        part.strip() for part in value.split(";") if part.strip() and part.split("=", 1)[0].strip() != ROUTING_COOKIE
    ]
    return "; ".join(kept)


def _hop_by_hop(headers: Headers) -> frozenset[str]:
    """The headers that describe only this connection: the fixed set plus whatever ``Connection`` names."""
    named = {
        token.strip().lower() for name, value in headers if name.lower() == "connection" for token in value.split(",")
    }
    return _HOP_BY_HOP | {token for token in named if token}


def forwarded_headers(headers: Headers, limit_bytes: int) -> Headers | None:
    """The request headers the desktop is told about, or None when they are more than the relay carries."""
    forwarded: Headers = []
    size = 0
    local = _hop_by_hop(headers)
    for name, value in headers:
        if name in local:
            continue
        if name == "cookie":
            value = _without_routing_cookie(value)
            if not value:
                continue
        size += len(name) + len(value)
        forwarded.append((name, value))
    if size > limit_bytes or len(forwarded) > MAX_HEADERS:
        return None
    return forwarded


def _is_routing_cookie_header(name: str, value: str) -> bool:
    return name == "set-cookie" and value.split("=", 1)[0].strip() == ROUTING_COOKIE


def response_headers(headers: Headers) -> list[tuple[bytes, bytes]] | None:
    """The desktop's response headers made safe to emit, or None when one of them could split the response."""
    safe: list[tuple[bytes, bytes]] = []
    local = _hop_by_hop(headers)
    for name, value in headers:
        lowered = name.lower()
        if not _HEADER_NAME.match(lowered) or any(char in value for char in "\r\n\0"):
            return None
        # A daemon must not be able to move the phone to another device by setting the cookie that routes it.
        if lowered in local or lowered.startswith("proxy-") or _is_routing_cookie_header(lowered, value):
            continue
        safe.append((lowered.encode("latin-1"), value.encode("latin-1")))
    return safe


class ReplyFor(Protocol):
    """Builds the relay's reply for a failure in the language and format this client asked for."""

    def __call__(self, failure: Failure, retry_after: int | None = None) -> Reply: ...


def reply_factory(headers: Headers) -> ReplyFor:
    accept = first_header(headers, "accept")
    language = first_header(headers, "accept-language")

    def make(failure: Failure, retry_after: int | None = None) -> Reply:
        return error_reply(failure, accept=accept, accept_language=language, retry_after=retry_after)

    return make


async def send_reply(send: Send, reply: Reply, *, head_only: bool = False) -> None:
    headers = [(name.encode("latin-1"), value.encode("latin-1")) for name, value in reply.headers]
    headers.append((b"content-length", str(len(reply.body)).encode("ascii")))
    await send({"type": "http.response.start", "status": reply.status, "headers": headers})
    await send({"type": "http.response.body", "body": b"" if head_only else reply.body})
