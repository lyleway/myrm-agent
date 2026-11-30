"""E2EE middleware, response side: whatever a route returns to an E2EE request leaves as ciphertext.

The routes below know nothing about E2EE. The browser in the test seals the request with a real session and opens
what comes back, so what the tests assert is what a relay on the wire could and could not read.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from starlette.responses import HTMLResponse, Response, StreamingResponse

from app.middleware.e2ee import E2EEMiddleware
from app.remote_access.e2ee import E2EE_CONTENT_TYPE, E2EECryptoError
from tests.support.asgi_exchange import AsgiExchange, run_to_completion
from tests.support.e2ee_browser import E2EEBrowser

_SECRET = "a-secret-the-relay-must-not-read"


def _app(*, chunks: list[bytes] | None = None, gate: asyncio.Event | None = None) -> FastAPI:
    app = FastAPI()

    @app.get("/data")
    async def _data() -> Response:
        return Response(
            json.dumps({"secret": _SECRET}),
            media_type="application/json",
            headers={"ETag": '"v1"', "X-Custom": "kept", "Last-Modified": "Wed, 21 Oct 2015 07:28:00 GMT"},
        )

    @app.get("/fails")
    async def _fails() -> None:
        raise HTTPException(status_code=404, detail=f"missing {_SECRET}")

    @app.get("/empty")
    async def _empty() -> Response:
        return Response(status_code=204)

    @app.get("/html")
    async def _html() -> HTMLResponse:
        return HTMLResponse(f"<p>{_SECRET}</p>")

    @app.get("/binary")
    async def _binary() -> StreamingResponse:
        async def parts() -> AsyncIterator[bytes]:
            yield b"first " + _SECRET.encode()
            yield b"second"

        return StreamingResponse(parts(), media_type="application/octet-stream")

    @app.get("/events")
    async def _events() -> StreamingResponse:
        async def parts() -> AsyncIterator[bytes]:
            for index, part in enumerate(chunks or []):
                if gate is not None and index == len(chunks or []) - 1:
                    await gate.wait()
                yield part

        return StreamingResponse(parts(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    app.add_middleware(E2EEMiddleware)
    return app


@pytest_asyncio.fixture
async def browser() -> E2EEBrowser:
    return await E2EEBrowser.connect()


async def _get(app: FastAPI, browser: E2EEBrowser, path: str) -> tuple[int, dict[str, str], bytes]:
    return await run_to_completion(AsgiExchange(app, "GET", path, headers=[("x-e2ee-session", browser.session_id)]))


class TestJsonResponses:
    @pytest.mark.asyncio
    async def test_the_body_is_sealed_and_opens_to_what_the_route_returned(self, browser: E2EEBrowser) -> None:
        status, headers, body = await _get(_app(), browser, "/data")

        assert status == 200
        assert _SECRET.encode() not in body
        assert browser.open_json("GET", "/data", body) == {"secret": _SECRET}
        assert headers["content-type"] == E2EE_CONTENT_TYPE

    @pytest.mark.asyncio
    async def test_the_headers_describe_the_sealed_body_and_forbid_caching_it(self, browser: E2EEBrowser) -> None:
        _, headers, body = await _get(_app(), browser, "/data")

        assert headers["content-length"] == str(len(body))
        # A cached copy would be served again with a counter the browser has already seen.
        assert headers["cache-control"] == "no-store"
        assert "etag" not in headers
        assert "last-modified" not in headers
        assert headers["x-custom"] == "kept"

    @pytest.mark.asyncio
    async def test_the_sealed_response_has_exactly_one_of_each_framing_header(self, browser: E2EEBrowser) -> None:
        """The route's own ``content-length`` describes the plaintext; keeping it next to the sealed one would split a proxy."""
        exchange = AsgiExchange(_app(), "GET", "/data", headers=[("x-e2ee-session", browser.session_id)])
        exchange.start()
        await exchange.finish()

        start = next(message for message in exchange.drain() if message["type"] == "http.response.start")
        names = [name.decode("latin-1").lower() for name, _ in start["headers"]]

        for name in ("content-length", "content-type", "cache-control"):
            assert names.count(name) == 1, name

    @pytest.mark.asyncio
    async def test_an_error_the_route_raises_is_sealed_with_its_status(self, browser: E2EEBrowser) -> None:
        status, _, body = await _get(_app(), browser, "/fails")

        assert status == 404
        assert _SECRET.encode() not in body
        assert browser.open_json("GET", "/fails", body) == {"detail": f"missing {_SECRET}"}

    @pytest.mark.asyncio
    async def test_a_response_without_a_body_passes_as_it_is(self, browser: E2EEBrowser) -> None:
        status, headers, body = await _get(_app(), browser, "/empty")

        assert (status, body) == (204, b"")
        assert headers.get("content-type") != E2EE_CONTENT_TYPE

    @pytest.mark.asyncio
    async def test_a_request_without_a_session_gets_the_plain_response(self) -> None:
        status, headers, body = await run_to_completion(AsgiExchange(_app(), "GET", "/data"))

        assert status == 200
        assert json.loads(body) == {"secret": _SECRET}
        assert headers["content-type"] == "application/json"


class TestEventStreams:
    @pytest.mark.asyncio
    async def test_each_event_is_sealed_and_the_stream_keeps_its_type(self, browser: E2EEBrowser) -> None:
        app = _app(chunks=[b"data: one\n\n", b"data: two\n\n"])

        status, headers, body = await _get(app, browser, "/events")

        assert status == 200
        assert _SECRET.encode() not in body
        assert headers["content-type"].startswith("text/event-stream")
        assert headers["cache-control"] == "no-store"
        assert browser.open_events("GET", "/events", body) == ["data: one\n\n", "data: two\n\n"]

    @pytest.mark.asyncio
    async def test_an_event_split_across_chunks_is_sealed_whole(self, browser: E2EEBrowser) -> None:
        app = _app(chunks=[b"data: a", b"bc\n\ndata: d\n\nda", b"ta: e\n", b"\n"])

        _, _, body = await _get(app, browser, "/events")

        assert browser.open_events("GET", "/events", body) == ["data: abc\n\n", "data: d\n\n", "data: e\n\n"]

    @pytest.mark.asyncio
    async def test_several_events_in_one_chunk_are_sealed_one_by_one(self, browser: E2EEBrowser) -> None:
        app = _app(chunks=[b"data: 1\n\ndata: 2\n\ndata: 3\n\n"])

        _, _, body = await _get(app, browser, "/events")

        assert browser.open_events("GET", "/events", body) == ["data: 1\n\n", "data: 2\n\n", "data: 3\n\n"]

    @pytest.mark.asyncio
    async def test_a_trailing_partial_event_is_sealed_when_the_stream_ends(self, browser: E2EEBrowser) -> None:
        app = _app(chunks=[b"data: complete\n\n", b"data: cut off"])

        _, _, body = await _get(app, browser, "/events")

        assert browser.open_events("GET", "/events", body) == ["data: complete\n\n", "data: cut off"]

    @pytest.mark.asyncio
    async def test_an_event_reaches_the_client_before_the_stream_is_done(self, browser: E2EEBrowser) -> None:
        gate = asyncio.Event()
        exchange = AsgiExchange(
            _app(chunks=[b"data: early\n\n", b"data: late\n\n"], gate=gate),
            "GET",
            "/events",
            headers=[("x-e2ee-session", browser.session_id)],
        )
        exchange.start()
        try:
            assert (await exchange.next_message())["type"] == "http.response.start"
            early = await exchange.next_message()

            assert early["more_body"] is True
            assert browser.open_events("GET", "/events", early["body"]) == ["data: early\n\n"]
            gate.set()
            await exchange.finish()
        finally:
            await exchange.cancel()

    @pytest.mark.asyncio
    async def test_a_keep_alive_comment_is_sealed_like_any_event(self, browser: E2EEBrowser) -> None:
        _, _, body = await _get(_app(chunks=[b": ping\n\n"]), browser, "/events")

        assert b"ping" not in body
        assert browser.open_events("GET", "/events", body) == [": ping\n\n"]


class TestWhatCannotBeSealed:
    @pytest.mark.asyncio
    async def test_html_is_replaced_by_a_sealed_error_instead_of_leaving_in_the_clear(self, browser: E2EEBrowser) -> None:
        status, _, body = await _get(_app(), browser, "/html")

        assert status == 500
        assert _SECRET.encode() not in body
        assert browser.open_json("GET", "/html", body) == {"detail": "E2EE cannot carry this response type"}

    @pytest.mark.asyncio
    async def test_a_binary_stream_is_refused_at_its_first_byte_and_the_rest_is_dropped(self, browser: E2EEBrowser) -> None:
        exchange = AsgiExchange(_app(), "GET", "/binary", headers=[("x-e2ee-session", browser.session_id)])

        status, _, body = await run_to_completion(exchange)

        assert exchange.app_error is None
        assert status == 500
        assert b"first" not in body and b"second" not in body
        assert browser.open_json("GET", "/binary", body) == {"detail": "E2EE cannot carry this response type"}


class TestWhatASealedResponseIsBoundTo:
    @pytest.mark.asyncio
    async def test_a_response_replayed_to_the_browser_is_refused(self, browser: E2EEBrowser) -> None:
        _, _, body = await _get(_app(), browser, "/data")
        browser.open_json("GET", "/data", body)

        with pytest.raises(E2EECryptoError):
            browser.open_json("GET", "/data", body)

    @pytest.mark.asyncio
    async def test_responses_that_complete_out_of_order_are_both_accepted(self, browser: E2EEBrowser) -> None:
        app = _app()
        _, _, first = await _get(app, browser, "/data")
        _, _, second = await _get(app, browser, "/data")

        assert browser.open_json("GET", "/data", second) == {"secret": _SECRET}
        assert browser.open_json("GET", "/data", first) == {"secret": _SECRET}

    @pytest.mark.asyncio
    async def test_a_response_sealed_for_one_endpoint_is_refused_as_the_answer_of_another(self, browser: E2EEBrowser) -> None:
        _, _, body = await _get(_app(), browser, "/data")

        with pytest.raises(E2EECryptoError):
            browser.open_json("GET", "/fails", body)

    @pytest.mark.asyncio
    async def test_a_sealed_event_is_not_accepted_as_a_json_response(self, browser: E2EEBrowser) -> None:
        _, _, body = await _get(_app(chunks=[b"data: x\n\n"]), browser, "/events")
        frame = json.loads(body.decode().split("\n\n")[0].removeprefix("event: e2ee_frame\ndata: "))

        with pytest.raises(E2EECryptoError):
            browser.open_json("GET", "/events", json.dumps(frame).encode())
