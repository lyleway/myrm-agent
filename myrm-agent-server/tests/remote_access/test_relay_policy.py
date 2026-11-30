"""What a phone may ask of this daemon through the relay, and which headers cross.

The relay is a courier this daemon does not trust, so every rule is enforced here. The tests state the rules as
examples: what is let through, what is refused and why, and what the headers of the local call and of the answer are.
"""

from __future__ import annotations

import pytest

from app.remote_access.relay.policy import Ingress, admit, downstream_headers, upstream_headers
from app.remote_access.relay.protocol import OpenRequest

_SEALED = [("X-E2EE-Session", "session-1")]
_INGRESS = Ingress(host="relay.example.net", scheme="https")


def _request(
    target: str,
    *,
    method: str = "GET",
    headers: list[tuple[str, str]] | None = None,
    peer: str = "203.0.113.9",
) -> OpenRequest:
    return OpenRequest(method, target, headers or [], peer)


@pytest.mark.parametrize(
    "target",
    [
        "/mobile",
        "/mobile/",
        "/mobile/status/abc?view=live",
        "/mobile/takeover/c-1",
        "/_next/static/chunks/main-1a2b.js",
        "/icons/icon-192.png",
        "/brand/logo.svg",
        "/manifest.json",
        "/theme-init.js",
        "/sw.js",
        "/api/i18n/deferred?locale=zh",
        "/favicon.ico",
        "/favicon-32.png",
    ],
)
def test_the_pages_and_assets_of_the_mobile_surface_are_let_through_for_get(target: str) -> None:
    assert admit(_request(target)) is None
    assert admit(_request(target, method="HEAD")) is None


def test_a_target_of_exactly_the_limit_is_let_through_and_one_byte_more_is_refused() -> None:
    at_limit = "/mobile/" + "a" * (8192 - len("/mobile/"))

    assert len(at_limit.encode()) == 8192
    assert admit(_request(at_limit)) is None
    assert admit(_request(at_limit + "a")) == "Request target is not allowed"


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT"])
def test_pages_are_read_only(method: str) -> None:
    assert admit(_request("/mobile", method=method)) == "Method not allowed"


@pytest.mark.parametrize(
    "target",
    [
        "/",
        "/settings",
        "/some-chat-id",
        "/mobile-app",
        "/_next",
        "/api/v1/agents",
        "/api/v1/files/upload",
        "/api/v1/remote-access/tunnel/start",
        "/api/v1/remote-access/tunnel/status",
        "/api/v1/remote-access/tailscale/status",
        "/api/v1/remote-access/relay",
        "/api/v1/remote-access/relay/anything",
        "/ws/stt/session",
        "/favicon.svg",
    ],
)
def test_everything_outside_the_mobile_surface_is_refused(target: str) -> None:
    assert admit(_request(target, headers=_SEALED)) == "Path is not available through the relay"


@pytest.mark.parametrize(
    "target",
    [
        "",
        "mobile",
        "*",
        "http://evil.example/mobile",
        "//evil.example/mobile",
        "/mobile//x",
        "/mobile/../api/v1/chats/c",
        "/mobile/./x",
        "/mobile/%2e%2e/x",
        "/mobile/%2E%2E/x",
        "/mobile/a%2Fb",
        "/mobile/a%2fb",
        "/mobile/a%5Cb",
        "/mobile/%252e%252e",
        "/mobile/%00",
        "/mobile/%",
        "/mobile/%zz",
        "/mobile/a b",
        "/mobile\\x",
        "/mobile#fragment",
        "/mobile/\u00e9",
        "/mobile/\x7f",
        "/mobile/\r\nx",
        "/mobile/" + "a" * 8200,
    ],
)
def test_a_target_that_a_layer_might_read_differently_is_refused(target: str) -> None:
    assert admit(_request(target, headers=_SEALED)) == "Request target is not allowed"


@pytest.mark.parametrize(
    "target",
    [
        "/mobile?pair=token",
        "/mobile?a=1&pair=token",
        "/mobile?PAIR=token",
        "/mobile?%70air=token",
        "/mobile?pair=",
        "/api/v1/chats/c/attach?pair=token",
    ],
)
def test_a_pairing_token_in_a_url_is_never_carried(target: str) -> None:
    assert admit(_request(target, headers=_SEALED)) == "A pairing token must not be sent in a URL through the relay"


def test_a_query_without_a_pair_key_is_fine() -> None:
    assert admit(_request("/mobile?paired=1&repair=2")) is None


@pytest.mark.parametrize(
    "target",
    [
        "/api/v1/remote-access/mobile/sessions",
        "/api/v1/remote-access/mobile/spawn",
        "/api/v1/remote-access/node/events",
        "/api/v1/remote-access/pairing-token",
        "/api/v1/remote-access/pairing-token/refresh",
        "/api/v1/chats/c-1/messages",
        "/api/v1/agents/agent-stream",
        "/api/v1/agents/chat/c-1/attach",
    ],
)
def test_the_mobile_control_api_is_admitted_only_when_sealed(target: str) -> None:
    assert admit(_request(target, method="POST", headers=_SEALED)) is None
    assert admit(_request(target, method="POST")) == "API calls through the relay must be end-to-end encrypted"


@pytest.mark.parametrize("value", ["", "   "])
def test_an_empty_session_header_does_not_count_as_sealed(value: str) -> None:
    assert admit(_request("/api/v1/chats/c-1/x", headers=[("x-e2ee-session", value)])) is not None


def test_the_session_header_is_matched_without_regard_to_case() -> None:
    assert admit(_request("/api/v1/chats/c-1/x", headers=[("x-e2ee-SESSION", "s")])) is None


def test_the_handshake_that_creates_the_session_needs_no_session() -> None:
    assert admit(_request("/api/v1/remote-access/e2ee/handshake", method="POST")) is None


@pytest.mark.parametrize("method", ["TRACE", "CONNECT", "OPTIONS", "PROPFIND"])
def test_unusual_api_methods_are_refused(method: str) -> None:
    assert admit(_request("/api/v1/chats/c-1/x", method=method, headers=_SEALED)) == "Method not allowed"


def test_the_method_is_matched_without_regard_to_case() -> None:
    assert admit(_request("/api/v1/chats/c-1/x", method="post", headers=_SEALED)) is None
    assert admit(_request("/mobile", method="get")) is None


def _as_dict(headers: list[tuple[str, str]]) -> dict[str, str]:
    assert len({name for name, _ in headers}) == len(headers), "a header was set twice"
    return dict(headers)


def test_the_local_call_carries_the_allowlisted_headers_and_this_daemons_account_of_the_phone() -> None:
    request = _request(
        "/api/v1/chats/c-1/x",
        method="POST",
        headers=[
            ("Accept", "application/e2ee+json"),
            ("Accept-Encoding", "br, gzip"),
            ("Content-Type", "application/e2ee+json"),
            ("Content-Length", "12"),
            ("X-E2EE-Session", "s1"),
            ("X-E2EE-Pair-Token", "ciphertext"),
            ("Next-Router-State-Tree", "tree"),
            ("User-Agent", "Mobile Safari"),
        ],
    )
    sent = _as_dict(upstream_headers(request, _INGRESS))
    assert sent == {
        "accept": "application/e2ee+json",
        "accept-encoding": "br, gzip",
        "content-type": "application/e2ee+json",
        "content-length": "12",
        "x-e2ee-session": "s1",
        "x-e2ee-pair-token": "ciphertext",
        "next-router-state-tree": "tree",
        "user-agent": "Mobile Safari",
        "host": "relay.example.net",
        "x-forwarded-host": "relay.example.net",
        "x-forwarded-proto": "https",
        "x-forwarded-for": "203.0.113.9",
        "x-myrm-ingress": "relay",
    }


def test_a_phone_cannot_pose_as_a_local_client_or_carry_credentials_in_headers() -> None:
    request = _request(
        "/mobile",
        headers=[
            ("Host", "localhost"),
            ("X-Forwarded-For", "127.0.0.1"),
            ("X-Forwarded-Host", "localhost"),
            ("X-Forwarded-Proto", "http"),
            ("Forwarded", "for=127.0.0.1"),
            ("X-Real-IP", "127.0.0.1"),
            ("X-Myrm-Ingress", "local"),
            ("X-Pair-Token", "plain-token"),
            ("Authorization", "Bearer x"),
            ("Tailscale-User-Login", "owner@example.com"),
            ("CF-Connecting-IP", "127.0.0.1"),
        ],
        peer="203.0.113.9",
    )
    sent = _as_dict(upstream_headers(request, _INGRESS))
    assert sent["host"] == "relay.example.net"
    assert sent["x-forwarded-for"] == "203.0.113.9"
    assert sent["x-forwarded-host"] == "relay.example.net"
    assert sent["x-forwarded-proto"] == "https"
    assert sent["x-myrm-ingress"] == "relay"
    for dropped in ("forwarded", "x-real-ip", "x-pair-token", "authorization", "tailscale-user-login", "cf-connecting-ip"):
        assert dropped not in sent


@pytest.mark.parametrize(
    ("peer", "expected"),
    [
        ("203.0.113.9", "203.0.113.9"),
        ("2001:db8::1", "2001:db8::1"),
        ("2001:0DB8:0:0:0:0:0:1", "2001:db8::1"),
        ("::ffff:198.51.100.4", "::ffff:198.51.100.4"),
    ],
)
def test_a_reported_phone_address_that_is_an_address_is_forwarded_in_canonical_form(peer: str, expected: str) -> None:
    assert _as_dict(upstream_headers(_request("/mobile", peer=peer), _INGRESS))["x-forwarded-for"] == expected


@pytest.mark.parametrize("peer", ["", "localhost", "127.0.0.1, evil", "not-an-ip", "1.2.3.4\r\nx-evil: 1", "999.1.1.1"])
def test_a_reported_phone_address_that_is_not_an_address_is_left_out(peer: str) -> None:
    assert "x-forwarded-for" not in _as_dict(upstream_headers(_request("/mobile", peer=peer), _INGRESS))


def test_a_phone_that_offers_no_encoding_is_given_identity() -> None:
    sent = _as_dict(upstream_headers(_request("/mobile"), _INGRESS))
    assert sent["accept-encoding"] == "identity"


def test_only_the_locale_cookie_is_forwarded() -> None:
    request = _request(
        "/mobile",
        headers=[("Cookie", "myrm_device=x; session=secret; NEXT_LOCALE=zh; other=1")],
    )
    assert _as_dict(upstream_headers(request, _INGRESS))["cookie"] == "NEXT_LOCALE=zh"


@pytest.mark.parametrize("cookie", ["session=secret", "NEXT_LOCALE=", "NEXT_LOCALE=<script>", "NEXT_LOCALE=" + "a" * 40])
def test_cookies_without_a_valid_locale_are_dropped_whole(cookie: str) -> None:
    assert "cookie" not in _as_dict(upstream_headers(_request("/mobile", headers=[("Cookie", cookie)]), _INGRESS))


@pytest.mark.parametrize(
    "header",
    [
        ("X-E2EE-Session", "a\r\nX-Evil: 1"),
        ("X-E2EE-Session", "a\nb"),
        ("X-E2EE-Session", "a\x00b"),
        ("X-E2EE-Session", "caf\u00e9"),
        ("x-e2ee-evil name", "v"),
        ("x-e2ee-\r\nevil", "v"),
        ("x-e2ee-" + "a" * 80, "v"),
    ],
)
def test_a_header_that_could_split_or_smuggle_a_line_is_not_forwarded(header: tuple[str, str]) -> None:
    sent = _as_dict(upstream_headers(_request("/mobile", headers=[header]), _INGRESS))
    assert header[0].lower() not in sent
    assert all("\r" not in value and "\n" not in value and "\0" not in value for value in sent.values())


def test_the_answer_loses_connection_state_banners_and_foreign_cookies() -> None:
    kept = downstream_headers(
        [
            ("Content-Type", "text/html"),
            ("ETag", '"abc"'),
            ("Cache-Control", "no-store"),
            ("Connection", "keep-alive"),
            ("Keep-Alive", "timeout=5"),
            ("Transfer-Encoding", "chunked"),
            ("Upgrade", "websocket"),
            ("Proxy-Authenticate", "Basic"),
            ("Server", "uvicorn"),
            ("X-Powered-By", "Next.js"),
            ("Set-Cookie", "NEXT_LOCALE=zh; Path=/"),
            ("Set-Cookie", "session=abc; HttpOnly"),
            ("Set-Cookie", "myrm_device=evil; Path=/"),
        ]
    )
    assert kept == [
        ("content-type", "text/html"),
        ("etag", '"abc"'),
        ("cache-control", "no-store"),
        ("set-cookie", "NEXT_LOCALE=zh; Path=/"),
    ]
