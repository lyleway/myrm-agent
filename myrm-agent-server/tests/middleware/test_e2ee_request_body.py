"""E2EE middleware, request side: a sealed request reaches the route as plaintext, through every layer below it.

The app (``tests/support/e2ee_request_app.py``) mirrors the production order, E2EE first, then a BaseHTTPMiddleware
layer standing in for Auth / SessionIdle / HostAllowlist, then the text sanitizer, then the route. Sessions and
ciphertext are real; the responses the routes give are sealed on the way out (``test_e2ee_sealed_response.py`` covers
that side, ``test_e2ee_request_frames.py`` what a frame is bound to).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from fastapi import Request
from starlette.responses import StreamingResponse

from app.middleware.e2ee import SESSION_UNKNOWN_CODE
from app.middleware.max_body_size import MAX_REQUEST_BODY_BYTES, MaxBodySizeMiddleware
from app.remote_access.e2ee import E2EE_SESSION_HEADER
from tests.support.asgi_exchange import AsgiExchange, run_to_completion
from tests.support.e2ee_browser import E2EEBrowser
from tests.support.e2ee_request_app import CHAT_PATH, PLAIN, SPEC_VERSIONS, STREAM_PATH, build_app, post


@pytest_asyncio.fixture
async def browser() -> E2EEBrowser:
    return await E2EEBrowser.connect()


class TestSealedBodyReachesTheRoute:
    @SPEC_VERSIONS
    @pytest.mark.asyncio
    async def test_a_plain_route_reads_the_plaintext(self, browser: E2EEBrowser, spec_version: str) -> None:
        seen = await post(browser, PLAIN, spec_version)

        assert seen["body"] == PLAIN

    @SPEC_VERSIONS
    @pytest.mark.asyncio
    async def test_a_streaming_route_reads_the_plaintext_and_streams(self, browser: E2EEBrowser, spec_version: str) -> None:
        exchange = AsgiExchange(
            build_app(),
            "POST",
            STREAM_PATH,
            headers=browser.headers(),
            body_chunks=(browser.body("POST", STREAM_PATH, PLAIN),),
            spec_version=spec_version,
        )

        status, _, body = await run_to_completion(exchange)

        assert status == 200
        assert browser.open_events("POST", STREAM_PATH, body) == ["data: " + json.dumps(PLAIN) + "\n\n", "data: done\n\n"]

    @pytest.mark.asyncio
    async def test_the_envelope_is_opened_whatever_content_type_it_travels_under(self, browser: E2EEBrowser) -> None:
        exchange = AsgiExchange(
            build_app(),
            "POST",
            CHAT_PATH,
            headers=browser.headers("application/json"),
            body_chunks=(browser.body("POST", CHAT_PATH, PLAIN),),
        )

        _, _, body = await run_to_completion(exchange)

        assert browser.open_json("POST", CHAT_PATH, body)["body"] == PLAIN  # type: ignore[index]

    @pytest.mark.asyncio
    async def test_a_body_that_arrives_in_pieces_is_opened_whole(self, browser: E2EEBrowser) -> None:
        envelope = browser.body("POST", CHAT_PATH, {"message": "x" * 5000})
        pieces = (envelope[:100], envelope[100:2000], envelope[2000:])
        exchange = AsgiExchange(build_app(), "POST", CHAT_PATH, headers=browser.headers(), body_chunks=pieces)

        _, _, body = await run_to_completion(exchange)

        assert browser.open_json("POST", CHAT_PATH, body)["body"] == {"message": "x" * 5000}  # type: ignore[index]

    @pytest.mark.asyncio
    async def test_the_route_sees_headers_that_describe_the_plaintext(self, browser: E2EEBrowser) -> None:
        exchange = AsgiExchange(
            build_app(),
            "POST",
            CHAT_PATH,
            headers=[*browser.headers(), ("content-length", "999")],
            body_chunks=(browser.body("POST", CHAT_PATH, PLAIN),),
        )

        _, _, body = await run_to_completion(exchange)

        seen = browser.open_json("POST", CHAT_PATH, body)
        assert seen["contentType"] == "application/json"  # type: ignore[index]
        assert seen["contentLength"] == str(len(json.dumps(PLAIN)))  # type: ignore[index]

    @pytest.mark.asyncio
    async def test_the_route_knows_which_session_the_request_came_through(self, browser: E2EEBrowser) -> None:
        seen = await post(browser, PLAIN)

        assert seen["sessionId"] == browser.session_id

    @pytest.mark.asyncio
    async def test_the_opened_text_still_goes_through_the_sanitizer(self, browser: E2EEBrowser) -> None:
        seen = await post(browser, {"message": "a\x00b"})

        assert seen["body"] == {"message": "ab"}

    @pytest.mark.asyncio
    async def test_any_path_of_an_e2ee_request_is_opened(self, browser: E2EEBrowser) -> None:
        app = build_app()

        @app.post("/api/v1/unrelated")
        async def _unrelated(request: Request) -> dict[str, object]:
            return {"body": await request.json()}

        exchange = AsgiExchange(
            app,
            "POST",
            "/api/v1/unrelated",
            headers=browser.headers(),
            body_chunks=(browser.body("POST", "/api/v1/unrelated", PLAIN),),
        )

        _, _, body = await run_to_completion(exchange)

        assert browser.open_json("POST", "/api/v1/unrelated", body) == {"body": PLAIN}

    @pytest.mark.asyncio
    async def test_a_request_without_a_body_goes_through(self, browser: E2EEBrowser) -> None:
        app = build_app()

        @app.post("/api/v1/chats/empty")
        async def _empty(request: Request) -> dict[str, object]:
            return {"length": len(await request.body())}

        exchange = AsgiExchange(app, "POST", "/api/v1/chats/empty", headers=browser.headers(), body_chunks=(b"",))

        status, _, body = await run_to_completion(exchange)

        assert status == 200
        assert browser.open_json("POST", "/api/v1/chats/empty", body) == {"length": 0}


class TestTheReceiveChannelStaysHonest:
    @pytest.mark.asyncio
    async def test_the_client_disconnect_stops_a_running_stream(self, browser: E2EEBrowser) -> None:
        """A phone that drops an SSE connection must stop the work behind it: the disconnect has to get through."""
        app = build_app()
        stopped = asyncio.Event()
        path = "/api/v1/chats/watch-stream"

        @app.post(path)
        async def _watch_stream(request: Request) -> StreamingResponse:
            await request.body()

            async def chunks() -> AsyncIterator[bytes]:
                try:
                    yield b"data: first\n\n"
                    await asyncio.Event().wait()
                finally:
                    stopped.set()

            return StreamingResponse(chunks(), media_type="text/event-stream")

        exchange = AsgiExchange(
            app, "POST", path, headers=browser.headers(), body_chunks=(browser.body("POST", path, PLAIN),), spec_version="2.3"
        )
        exchange.start()
        try:
            assert (await exchange.next_message())["type"] == "http.response.start"
            first = await exchange.next_message()
            assert browser.open_events("POST", path, first["body"]) == ["data: first\n\n"]
            exchange.disconnect()
            await asyncio.wait_for(stopped.wait(), timeout=5)
            await exchange.finish()
        finally:
            await exchange.cancel()

        assert exchange.app_error is None

    @pytest.mark.asyncio
    async def test_a_stream_reaches_the_client_before_the_route_is_done(self, browser: E2EEBrowser) -> None:
        gate = asyncio.Event()
        exchange = AsgiExchange(
            build_app(gate),
            "POST",
            STREAM_PATH,
            headers=browser.headers(),
            body_chunks=(browser.body("POST", STREAM_PATH, PLAIN),),
        )
        exchange.start()
        try:
            assert (await exchange.next_message())["type"] == "http.response.start"
            first = await exchange.next_message()

            assert browser.open_events("POST", STREAM_PATH, first["body"]) == ["data: " + json.dumps(PLAIN) + "\n\n"]
            assert first["more_body"] is True
            gate.set()
            await exchange.finish()
        finally:
            await exchange.cancel()

    @pytest.mark.asyncio
    async def test_a_client_that_drops_mid_body_is_left_to_the_layer_that_answers_for_disconnects(
        self, browser: E2EEBrowser
    ) -> None:
        app = build_app()
        app.add_middleware(MaxBodySizeMiddleware, max_size=MAX_REQUEST_BODY_BYTES)
        exchange = AsgiExchange(
            app,
            "POST",
            CHAT_PATH,
            headers=browser.headers(),
            body_chunks=(browser.body("POST", CHAT_PATH, PLAIN)[:50],),
            truncated=True,
        )

        exchange.start()
        await exchange.finish()

        assert exchange.app_error is None
        assert exchange.drain() == []


class TestWhatTheMiddlewareRefuses:
    @pytest.mark.asyncio
    async def test_a_forged_envelope_never_reaches_the_route(self, browser: E2EEBrowser) -> None:
        envelope = json.loads(browser.body("POST", CHAT_PATH, PLAIN))
        envelope["c"] = envelope["c"][:-4] + "AAAA"
        exchange = AsgiExchange(
            build_app(), "POST", CHAT_PATH, headers=browser.headers(), body_chunks=(json.dumps(envelope).encode(),)
        )

        status, _, body = await run_to_completion(exchange)

        assert status == 400
        assert json.loads(body) == {"detail": "E2EE decrypt failed"}

    @pytest.mark.parametrize("body", [b'{"v": 2}', b'{"v": 1, "c": "AAAA"}', b"not json", b'["c"]'])
    @pytest.mark.asyncio
    async def test_a_body_that_is_not_an_envelope_of_this_version_is_refused(self, browser: E2EEBrowser, body: bytes) -> None:
        exchange = AsgiExchange(build_app(), "POST", CHAT_PATH, headers=browser.headers(), body_chunks=(body,))

        status, _, _ = await run_to_completion(exchange)

        assert status == 400

    @pytest.mark.asyncio
    async def test_plaintext_json_on_an_e2ee_session_is_refused_not_passed_on(self, browser: E2EEBrowser) -> None:
        """An E2EE session carries nothing in the clear: a plain body would let a downgrade through unnoticed."""
        exchange = AsgiExchange(
            build_app(),
            "POST",
            CHAT_PATH,
            headers=browser.headers("application/json"),
            body_chunks=(json.dumps(PLAIN).encode(),),
        )

        status, _, _ = await run_to_completion(exchange)

        assert status == 400

    @pytest.mark.asyncio
    async def test_an_unknown_session_is_answered_409_before_any_handler_runs(self, browser: E2EEBrowser) -> None:
        reached: list[str] = []
        app = build_app()

        @app.post("/api/v1/chats/tripwire")
        async def _tripwire() -> dict[str, object]:
            reached.append("handler")
            return {}

        exchange = AsgiExchange(
            app,
            "POST",
            "/api/v1/chats/tripwire",
            headers=[("content-type", "application/e2ee+json"), (E2EE_SESSION_HEADER, "no-such-session")],
            body_chunks=(browser.body("POST", "/api/v1/chats/tripwire", PLAIN),),
        )

        status, headers, body = await run_to_completion(exchange)

        assert status == 409
        assert json.loads(body)["code"] == SESSION_UNKNOWN_CODE
        assert headers["cache-control"] == "no-store"
        assert reached == []

    @pytest.mark.asyncio
    async def test_a_request_without_a_session_header_is_not_touched(self) -> None:
        exchange = AsgiExchange(
            build_app(),
            "POST",
            CHAT_PATH,
            headers=[("content-type", "application/json")],
            body_chunks=(json.dumps(PLAIN).encode(),),
        )

        status, headers, body = await run_to_completion(exchange)

        assert status == 200
        assert json.loads(body)["body"] == PLAIN
        assert headers["content-type"] == "application/json"
