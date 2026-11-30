"""One phone request through the connector: what the local WebUI is asked, what the phone is answered, and the limits."""

from __future__ import annotations

import asyncio
import gzip
import hashlib
from dataclasses import dataclass, field

import pytest
from myrm_agent_relay import protocol as wire
from starlette.types import Receive, Scope, Send

from app.remote_access.relay import session as session_module
from app.remote_access.relay import streams as streams_module
from app.remote_access.relay.connector import LinkState
from app.remote_access.relay.policy import Ingress
from app.remote_access.relay.protocol import Frame, Kind, OpenRequest
from app.remote_access.relay.streams import Stream
from tests.support.relay_rig import (
    FakeRelay,
    WebUI,
    linked,
    read_body,
    relay_credit,
    relay_data,
    relay_end,
    relay_open,
    relay_reset,
    reply,
)

_SEALED = [("x-e2ee-session", "session-1")]
_UPLOAD = "/api/v1/chats/c-1/upload"


@dataclass(slots=True)
class Answer:
    head: wire.ResponseHead | None = None
    body: bytearray = field(default_factory=bytearray)
    reset: wire.Reset | None = None
    ended: bool = False
    credit: int = 0
    data_frames: list[int] = field(default_factory=list)


async def answer_of(relay: FakeRelay, stream: int, *, grant: bool = True) -> Answer:
    """Read the connector's frames for ``stream`` until it ends or resets, returning credit like a healthy relay."""
    answer = Answer()
    while not (answer.ended or answer.reset):
        frame = await relay.next_frame()
        if frame.stream != stream:
            continue
        if frame.kind is wire.Kind.HEAD:
            answer.head = wire.parse_head(frame.payload)
        elif frame.kind is wire.Kind.DATA:
            answer.body.extend(frame.payload)
            answer.data_frames.append(len(frame.payload))
            if grant:
                await relay.send(relay_credit(stream, len(frame.payload)))
        elif frame.kind is wire.Kind.CREDIT:
            answer.credit += wire.parse_credit(frame.payload)
        elif frame.kind is wire.Kind.END:
            answer.ended = True
        elif frame.kind is wire.Kind.RESET:
            answer.reset = wire.parse_reset(frame.payload)
    return answer


async def get(relay: FakeRelay, stream: int, target: str, **options: object) -> Answer:
    await relay.send(relay_open(stream, target, **options))  # type: ignore[arg-type]
    await relay.send(relay_end(stream))
    return await answer_of(relay, stream)


def _hanging(seen: dict[str, object]) -> object:
    async def handler(_scope: Scope, receive: Receive, _send: Send) -> None:
        started, disconnected = seen["started"], seen["disconnected"]
        assert isinstance(started, asyncio.Event) and isinstance(disconnected, asyncio.Event)
        started.set()
        while (await receive())["type"] != "http.disconnect":
            pass
        disconnected.set()

    return handler


def _signals() -> dict[str, object]:
    return {"started": asyncio.Event(), "disconnected": asyncio.Event()}


async def test_a_page_request_is_answered_with_the_local_pages_status_headers_and_body(
    fake_relay: FakeRelay, webui: WebUI
) -> None:
    async def page(_scope: Scope, _receive: Receive, send: Send) -> None:
        await reply(send, 200, b"<html>hello</html>", [(b"content-type", b"text/html"), (b"etag", b'"v1"')])

    webui.handlers["/mobile/page"] = page
    async with linked(fake_relay.base_url, webui.port) as link:
        await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        answer = await get(fake_relay, 1, "/mobile/page")

    assert answer.head is not None and answer.head.status == 200
    assert dict(answer.head.headers)["content-type"] == "text/html"
    assert dict(answer.head.headers)["etag"] == '"v1"'
    assert bytes(answer.body) == b"<html>hello</html>"
    assert answer.ended


async def test_the_local_webui_is_told_who_the_phone_is_by_this_daemon_and_not_by_the_phone(
    fake_relay: FakeRelay, webui: WebUI
) -> None:
    async with linked(fake_relay.base_url, webui.port) as link:
        await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        await get(
            fake_relay,
            1,
            "/mobile/x?a=1",
            headers=[
                ("Accept-Language", "zh-CN"),
                ("Host", "localhost"),
                ("X-Forwarded-For", "127.0.0.1"),
                ("X-Pair-Token", "plain"),
                ("X-Myrm-Ingress", "local"),
            ],
            peer="198.51.100.4",
        )

    seen = webui.seen[0]
    assert seen.target == "/mobile/x?a=1"
    assert seen.headers["host"] == f"127.0.0.1:{fake_relay.port}"
    assert seen.headers["x-forwarded-for"] == "198.51.100.4"
    assert seen.headers["x-forwarded-proto"] == "http"
    assert seen.headers["x-myrm-ingress"] == "relay"
    assert seen.headers["accept-language"] == "zh-CN"
    assert seen.headers["accept-encoding"] == "identity"
    assert "x-pair-token" not in seen.headers


@pytest.mark.parametrize(
    ("target", "reason"),
    [
        ("/api/v1/agents", "Path is not available through the relay"),
        ("/api/v1/remote-access/tunnel/start", "Path is not available through the relay"),
        ("/mobile?pair=token", "A pairing token must not be sent in a URL through the relay"),
        ("/api/v1/chats/c-1/messages", "API calls through the relay must be end-to-end encrypted"),
        ("/mobile/../api/v1/chats/c", "Request target is not allowed"),
    ],
)
async def test_a_request_the_policy_refuses_is_reset_forbidden_and_never_reaches_the_webui(
    fake_relay: FakeRelay, webui: WebUI, target: str, reason: str
) -> None:
    async with linked(fake_relay.base_url, webui.port) as link:
        await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        answer = await get(fake_relay, 1, target)

    assert answer.reset == wire.Reset(wire.ResetCode.FORBIDDEN, reason)
    assert answer.head is None
    assert webui.seen == []


async def test_the_local_answer_loses_connection_state_banners_and_foreign_cookies(fake_relay: FakeRelay, webui: WebUI) -> None:
    async def page(_scope: Scope, _receive: Receive, send: Send) -> None:
        await reply(
            send,
            200,
            b"x",
            [
                (b"x-powered-by", b"Next.js"),
                (b"set-cookie", b"NEXT_LOCALE=zh; Path=/"),
                (b"set-cookie", b"session=abc; HttpOnly"),
                (b"x-app", b"kept"),
            ],
        )

    webui.handlers["/mobile/page"] = page
    async with linked(fake_relay.base_url, webui.port) as link:
        await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        answer = await get(fake_relay, 1, "/mobile/page")

    assert answer.head is not None
    names = [name for name, _ in answer.head.headers]
    assert "server" not in names
    assert "x-powered-by" not in names
    assert [value for name, value in answer.head.headers if name == "set-cookie"] == ["NEXT_LOCALE=zh; Path=/"]
    assert ("x-app", "kept") in answer.head.headers


async def test_a_head_request_gets_the_head_and_no_body(fake_relay: FakeRelay, webui: WebUI) -> None:
    async with linked(fake_relay.base_url, webui.port) as link:
        await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        answer = await get(fake_relay, 1, "/mobile/x", method="HEAD")

    assert answer.head is not None and answer.head.status == 200
    assert answer.ended and bytes(answer.body) == b""
    assert webui.seen[0].method == "HEAD"


async def test_a_compressed_answer_reaches_the_phone_as_the_local_webui_sent_it(fake_relay: FakeRelay, webui: WebUI) -> None:
    payload = gzip.compress(b"compressible " * 200)

    async def page(_scope: Scope, _receive: Receive, send: Send) -> None:
        await reply(send, 200, payload, [(b"content-encoding", b"gzip"), (b"content-type", b"text/plain")])

    webui.handlers["/mobile/zip"] = page
    async with linked(fake_relay.base_url, webui.port) as link:
        await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        answer = await get(fake_relay, 1, "/mobile/zip", headers=[("Accept-Encoding", "gzip")])

    assert bytes(answer.body) == payload
    assert answer.head is not None
    assert dict(answer.head.headers)["content-encoding"] == "gzip"
    assert webui.seen[0].headers["accept-encoding"] == "gzip"


async def test_a_redirect_is_handed_to_the_phone_and_not_followed_here(fake_relay: FakeRelay, webui: WebUI) -> None:
    async def moved(_scope: Scope, _receive: Receive, send: Send) -> None:
        await reply(send, 302, b"", [(b"location", b"/mobile/next")])

    webui.handlers["/mobile/old"] = moved
    async with linked(fake_relay.base_url, webui.port) as link:
        await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        answer = await get(fake_relay, 1, "/mobile/old")

    assert answer.head is not None and answer.head.status == 302
    assert dict(answer.head.headers)["location"] == "/mobile/next"
    assert [seen.target for seen in webui.seen] == ["/mobile/old"]


async def test_a_request_body_flows_to_the_webui_and_credit_flows_back_as_it_is_consumed(
    fake_relay: FakeRelay, webui: WebUI
) -> None:
    chunks = [bytes([index]) * 50_000 for index in range(3)]

    async def upload(_scope: Scope, receive: Receive, send: Send) -> None:
        digest = hashlib.sha256(await read_body(receive)).hexdigest()
        await reply(send, 200, digest.encode())

    webui.handlers[_UPLOAD] = upload
    async with linked(fake_relay.base_url, webui.port) as link:
        await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        await fake_relay.send(relay_open(1, _UPLOAD, method="POST", headers=[*_SEALED, ("Content-Length", str(150_000))]))
        for chunk in chunks:
            await fake_relay.send(relay_data(1, chunk))
        await fake_relay.send(relay_end(1))
        answer = await answer_of(fake_relay, 1)

    assert bytes(answer.body) == hashlib.sha256(b"".join(chunks)).hexdigest().encode()
    assert answer.credit == 150_000
    assert webui.seen[0].headers["content-length"] == "150000"


async def test_a_large_answer_is_sent_only_as_far_as_the_relay_has_granted_credit(fake_relay: FakeRelay, webui: WebUI) -> None:
    chunk = b"z" * 128 * 1024
    total = 5 * len(chunk)

    async def big(_scope: Scope, _receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        for _ in range(4):
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
        await send({"type": "http.response.body", "body": chunk})

    webui.handlers["/mobile/big"] = big
    async with linked(fake_relay.base_url, webui.port) as link:
        await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        await fake_relay.send(relay_open(1, "/mobile/big"))
        await fake_relay.send(relay_end(1))

        received = 0
        await fake_relay.frame_of(wire.Kind.HEAD, 1)
        while received < wire.WINDOW:
            frame = await fake_relay.frame_of(wire.Kind.DATA, 1)
            assert len(frame.payload) <= wire.MAX_CHUNK
            received += len(frame.payload)
        assert received == wire.WINDOW
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(fake_relay.next_frame(), 0.4)

        await fake_relay.send(relay_credit(1, wire.MAX_CHUNK))
        while received < wire.WINDOW + wire.MAX_CHUNK:
            received += len((await fake_relay.frame_of(wire.Kind.DATA, 1)).payload)
        assert received == wire.WINDOW + wire.MAX_CHUNK
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(fake_relay.next_frame(), 0.4)

        await fake_relay.send(relay_credit(1, total))
        while received < total:
            received += len((await fake_relay.frame_of(wire.Kind.DATA, 1)).payload)
        await fake_relay.frame_of(wire.Kind.END, 1)

    assert received == total


async def test_a_small_event_is_sent_on_at_once_and_not_held_for_the_rest_of_the_stream(
    fake_relay: FakeRelay, webui: WebUI
) -> None:
    gate = asyncio.Event()

    async def events(_scope: Scope, _receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/event-stream")]})
        await send({"type": "http.response.body", "body": b"data: one\n\n", "more_body": True})
        await gate.wait()
        await send({"type": "http.response.body", "body": b"data: two\n\n"})

    webui.handlers["/mobile/events"] = events
    async with linked(fake_relay.base_url, webui.port) as link:
        await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        await fake_relay.send(relay_open(1, "/mobile/events"))
        await fake_relay.send(relay_end(1))

        first = await fake_relay.frame_of(wire.Kind.DATA, 1)
        assert first.payload == b"data: one\n\n"
        gate.set()
        second = await fake_relay.frame_of(wire.Kind.DATA, 1)
        assert second.payload == b"data: two\n\n"
        await fake_relay.frame_of(wire.Kind.END, 1)


async def test_a_reset_from_the_relay_cancels_the_local_call(fake_relay: FakeRelay, webui: WebUI) -> None:
    signals = _signals()
    webui.handlers["/mobile/hang"] = _hanging(signals)  # type: ignore[assignment]
    async with linked(fake_relay.base_url, webui.port) as link:
        await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        await fake_relay.send(relay_open(1, "/mobile/hang"))
        await asyncio.wait_for(signals["started"].wait(), 5)  # type: ignore[attr-defined]

        await fake_relay.send(relay_reset(1))

        await asyncio.wait_for(signals["disconnected"].wait(), 5)  # type: ignore[attr-defined]
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(fake_relay.next_frame(), 0.2)


async def test_stopping_the_connector_cancels_the_calls_in_flight(fake_relay: FakeRelay, webui: WebUI) -> None:
    signals = _signals()
    webui.handlers["/mobile/hang"] = _hanging(signals)  # type: ignore[assignment]
    async with linked(fake_relay.base_url, webui.port) as link:
        await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        await fake_relay.send(relay_open(1, "/mobile/hang"))
        await asyncio.wait_for(signals["started"].wait(), 5)  # type: ignore[attr-defined]

        link.task.cancel()

        await asyncio.wait_for(signals["disconnected"].wait(), 5)  # type: ignore[attr-defined]


async def test_a_local_webui_that_is_down_is_reported_as_an_upstream_failure(fake_relay: FakeRelay) -> None:
    async with linked(fake_relay.base_url, 1) as link:
        await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        answer = await get(fake_relay, 1, "/mobile/x")

    assert answer.reset == wire.Reset(wire.ResetCode.UPSTREAM, "The local WebUI call failed")


async def test_a_local_webui_that_does_not_answer_in_time_is_reported_as_a_timeout(
    fake_relay: FakeRelay, webui: WebUI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(streams_module, "HEAD_TIMEOUT_SECONDS", 0.2)
    signals = _signals()
    webui.handlers["/mobile/hang"] = _hanging(signals)  # type: ignore[assignment]
    async with linked(fake_relay.base_url, webui.port) as link:
        await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        answer = await get(fake_relay, 1, "/mobile/hang")

    assert answer.reset == wire.Reset(wire.ResetCode.TIMEOUT, "The local WebUI did not answer in time")


async def test_a_local_call_that_breaks_after_the_head_resets_the_stream(fake_relay: FakeRelay, webui: WebUI) -> None:
    async def truncated(_scope: Scope, _receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"1000")]})
        await send({"type": "http.response.body", "body": b"short"})

    webui.handlers["/mobile/cut"] = truncated
    async with linked(fake_relay.base_url, webui.port) as link:
        await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        answer = await get(fake_relay, 1, "/mobile/cut")

    assert answer.head is not None and answer.head.status == 200
    assert answer.reset is not None and answer.reset.code == wire.ResetCode.UPSTREAM
    assert not answer.ended


async def test_a_slow_request_does_not_hold_up_another(fake_relay: FakeRelay, webui: WebUI) -> None:
    signals = _signals()
    webui.handlers["/mobile/hang"] = _hanging(signals)  # type: ignore[assignment]
    async with linked(fake_relay.base_url, webui.port) as link:
        await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        await fake_relay.send(relay_open(1, "/mobile/hang"))
        await asyncio.wait_for(signals["started"].wait(), 5)  # type: ignore[attr-defined]

        quick = await get(fake_relay, 3, "/mobile/x")

        assert quick.head is not None and quick.head.status == 200
        assert not signals["disconnected"].is_set()  # type: ignore[attr-defined]


async def test_requests_beyond_the_per_connection_cap_are_answered_busy(
    fake_relay: FakeRelay, webui: WebUI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session_module, "MAX_STREAMS", 2)
    signals = _signals()
    webui.handlers["/mobile/hang"] = _hanging(signals)  # type: ignore[assignment]
    async with linked(fake_relay.base_url, webui.port) as link:
        await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        for stream in (1, 3, 5):
            await fake_relay.send(relay_open(stream, "/mobile/hang"))
        frame = await fake_relay.frame_of(wire.Kind.RESET, 5)

    assert wire.parse_reset(frame.payload).code == wire.ResetCode.BUSY


class _NeverAnswers:
    async def open(self, *_args: object) -> object:
        await asyncio.sleep(60)
        raise AssertionError("unreachable")


async def _stream_that_waits_for_the_local_call(method: str = "POST") -> Stream:
    async def sink(_frame: Frame) -> None:
        return None

    stream = Stream(
        1,
        OpenRequest(method, _UPLOAD, list(_SEALED), "203.0.113.9"),
        send=sink,
        upstream=_NeverAnswers(),  # type: ignore[arg-type]
        ingress=Ingress("relay.example.net", "https"),
        finished=lambda _stream_id: None,
    )
    stream.start()
    await asyncio.sleep(0)
    return stream


async def test_a_relay_that_sends_more_request_data_than_it_was_given_credit_for_is_refused() -> None:
    stream = await _stream_that_waits_for_the_local_call()
    try:
        chunk = Frame(Kind.DATA, 1, b"x" * wire.MAX_CHUNK)
        accepted = 0
        while stream.feed(chunk):
            accepted += 1
            assert accepted < 20, "the overrun was never refused"
        assert accepted == (wire.WINDOW + wire.MAX_CHUNK) // wire.MAX_CHUNK
    finally:
        stream.cancel()
        await stream.wait()


async def test_a_body_a_bodyless_request_receives_is_dropped_not_kept() -> None:
    stream = await _stream_that_waits_for_the_local_call("GET")
    try:
        for _ in range(100):
            assert stream.feed(Frame(Kind.DATA, 1, b"x" * wire.MAX_CHUNK))
    finally:
        stream.cancel()
        await stream.wait()


async def test_a_malformed_credit_or_reset_payload_is_a_protocol_violation() -> None:
    stream = await _stream_that_waits_for_the_local_call()
    try:
        assert not stream.feed(Frame(Kind.CREDIT, 1, b"\x00"))
        assert not stream.feed(Frame(Kind.RESET, 1, b"not json"))
    finally:
        stream.cancel()
        await stream.wait()
