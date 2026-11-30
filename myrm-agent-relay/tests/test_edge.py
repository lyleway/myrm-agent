"""The header and target rules at the relay's edge, one function at a time."""

from __future__ import annotations

import pytest

from myrm_agent_relay.edge import (
    MAX_HEADERS,
    ROUTING_COOKIE,
    forwarded_headers,
    request_target,
    response_headers,
    routing_cookie,
)

_DEVICE = "A" * 22


@pytest.mark.parametrize(
    ("scope", "expected"),
    [
        ({"raw_path": b"/mobile/a%2Fb", "query_string": b"x=1&y=%20"}, "/mobile/a%2Fb?x=1&y=%20"),
        ({"raw_path": b"/mobile", "query_string": b""}, "/mobile"),
        ({"path": "/mobile/caf\u00e9", "query_string": b""}, "/mobile/caf%C3%A9"),
        ({"raw_path": b"mobile"}, None),
        ({"raw_path": b"/a b"}, None),
        ({"raw_path": b"/a\x00b"}, None),
        ({"raw_path": b"/a\r\nb"}, None),
        ({"raw_path": "/caf\u00e9".encode()}, None),
    ],
    ids=["raw-kept", "no-query", "decoded-path-quoted", "no-slash", "space", "nul", "crlf", "non-ascii"],
)
def test_the_target_is_kept_as_sent_and_refused_when_it_could_not_be_a_target(
    scope: dict[str, object], expected: str | None
) -> None:
    assert request_target(scope) == expected


def test_the_routing_cookie_names_a_device_only_when_it_is_well_formed() -> None:
    assert routing_cookie([("cookie", f"theme=dark; {ROUTING_COOKIE}={_DEVICE}")]) == _DEVICE
    assert routing_cookie([("cookie", f"{ROUTING_COOKIE}=short")]) is None
    assert routing_cookie([("cookie", f"{ROUTING_COOKIE}={'A' * 80}")]) is None
    assert routing_cookie([("cookie", "theme=dark")]) is None
    assert routing_cookie([("cookie", "\x00=="), ("cookie", f"{ROUTING_COOKIE}={_DEVICE}")]) == _DEVICE
    assert routing_cookie([("x-other", f"{ROUTING_COOKIE}={_DEVICE}")]) is None


def test_the_desktop_never_sees_the_routing_cookie_or_connection_state() -> None:
    headers = [
        ("host", "relay.example"),
        ("connection", "keep-alive, X-Private"),
        ("x-private", "hidden"),
        ("upgrade", "websocket"),
        ("transfer-encoding", "chunked"),
        ("cookie", f"{ROUTING_COOKIE}={_DEVICE}; NEXT_LOCALE=zh"),
        ("cookie", f"{ROUTING_COOKIE}={_DEVICE}"),
        ("accept", "text/html"),
    ]
    assert forwarded_headers(headers, 16 * 1024) == [
        ("host", "relay.example"),
        ("cookie", "NEXT_LOCALE=zh"),
        ("accept", "text/html"),
    ]


def test_more_headers_than_the_relay_carries_are_refused() -> None:
    assert forwarded_headers([("x-a", "b")] * MAX_HEADERS, 1 << 20) is not None
    assert forwarded_headers([("x-a", "b")] * (MAX_HEADERS + 1), 1 << 20) is None
    assert forwarded_headers([("x-big", "v" * 1000)], 999) is None
    assert forwarded_headers([("x-big", "v" * 1000)], 1005) is not None


def test_a_response_cannot_split_set_hop_by_hop_state_or_move_the_phone() -> None:
    headers = [
        ("Content-Type", "text/plain"),
        ("Connection", "close, x-trailer-note"),
        ("X-Trailer-Note", "gone"),
        ("Keep-Alive", "timeout=5"),
        ("Proxy-Whatever", "x"),
        ("Set-Cookie", f"{ROUTING_COOKIE}={_DEVICE}; Path=/"),
        ("Set-Cookie", "NEXT_LOCALE=zh; Path=/"),
        ("X-Fine", "yes"),
    ]
    assert response_headers(headers) == [
        (b"content-type", b"text/plain"),
        (b"set-cookie", b"NEXT_LOCALE=zh; Path=/"),
        (b"x-fine", b"yes"),
    ]


@pytest.mark.parametrize(
    "header",
    [
        ("x-evil", "a\r\nset-cookie: b=c"),
        ("x-evil", "a\nb"),
        ("x-evil", "a\x00b"),
        ("bad name", "v"),
        ("", "v"),
        ("a:b", "v"),
    ],
)
def test_a_response_header_that_could_split_the_response_makes_the_whole_head_unusable(
    header: tuple[str, str],
) -> None:
    assert response_headers([("content-type", "text/plain"), header]) is None
