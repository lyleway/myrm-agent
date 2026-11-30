"""E2EE middleware, request side: a sealed request reaches the route as plaintext, through every layer below it.

The app mirrors the production order, E2EE first, then a BaseHTTPMiddleware layer standing in for Auth /
SessionIdle / HostAllowlist, then the text sanitizer, then the route. Sessions and ciphertext are real; the
responses the routes give are sealed on the way out (``test_e2ee_sealed_response.py`` covers that side).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from fastapi import FastAPI, Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response, StreamingResponse

from app.middleware.e2ee import SESSION_UNKNOWN_CODE, E2EEMiddleware
from app.middleware.max_body_size import MAX_REQUEST_BODY_BYTES, MaxBodySizeMiddleware
from app.middleware.text_sanitizer_middleware import TextSanitizerMiddleware
from app.remote_access.e2ee import E2EE_PAIR_CIPHERTEXT_HEADER, E2EE_SESSION_HEADER, FrameKind, get_e2ee_session_store
from tests.support.asgi_exchange import AsgiExchange, run_to_completion
from tests.support.e2ee_browser import E2EEBrowser

_CHAT_PATH = "/api/v1/chats/c1"
_STREAM_PATH = "/api/v1/agents/agent-stream"
_PLAIN = {"message": "hello", "n": 7}


class _LayerBelowE2EE(BaseHTTPMiddleware):
    """Stands in for the BaseHTTPMiddleware layers that sit between E2EE and the routes in production."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        return await call_next(request)


def _build_app(stream_gate: asyncio.Event | None = None) -> FastAPI:
    app = FastAPI()

    @app.post(_CHAT_PATH)
    async def _chat(request: Request) -> dict[str, object]:
        return {
            "body": await request.json(),
            "contentType": request.headers.get("content-type"),
            "contentLength": request.headers.get("content-length"),
            "pairToken": getattr(request.state, "e2ee_pair_token", None),
            "sessionId": getattr(request.state, "e2ee_session_id", None),
        }

    @app.get(_CHAT_PATH)
    async def _chat_get(request: Request) -> dict[str, object]:
        return {"pairToken": getattr(request.state, "e2ee_pair_token", None)}

    @app.post(_STREAM_PATH)
    async def _stream(request: Request) -> StreamingResponse:
        payload = await request.json()

        async def chunks() -> AsyncIterator[bytes]:
            yield b"data: " + json.dumps(payload).encode() + b"\n\n"
            if stream_gate is not None:
                await stream_gate.wait()
            yield b"data: done\n\n"

        return StreamingResponse(chunks(), media_type="text/event-stream")

    app.add_middleware(TextSanitizerMiddleware)
    app.add_middleware(_LayerBelowE2EE)
    app.add_middleware(E2EEMiddleware)
    return app


@pytest_asyncio.fixture
async def browser() -> E2EEBrowser:
    return await E2EEBrowser.connect()


async def _post(browser: E2EEBrowser, payload: object, spec_version: str = "2.4") -> dict[str, object]:
    exchange = AsgiExchange(
        _build_app(),
        "POST",
        _CHAT_PATH,
        headers=browser.headers(),
        body_chunks=(browser.body("POST", _CHAT_PATH, payload),),
        spec_version=spec_version,
    )
    status, _, body = await run_to_completion(exchange)
    assert status == 200
    opened = browser.open_json("POST", _CHAT_PATH, body)
    assert isinstance(opened, dict)
    return opened


# Uvicorn announces 2.3; a server that implements 2.4 is the other shape a route can meet.
_SPEC_VERSIONS = pytest.mark.parametrize("spec_version", ["2.3", "2.4"])


class TestSealedBodyReachesTheRoute:
    @_SPEC_VERSIONS
    @pytest.mark.asyncio
    async def test_a_plain_route_reads_the_plaintext(self, browser: E2EEBrowser, spec_version: str) -> None:
        seen = await _post(browser, _PLAIN, spec_version)

        assert seen["body"] == _PLAIN

    @_SPEC_VERSIONS
    @pytest.mark.asyncio
    async def test_a_streaming_route_reads_the_plaintext_and_streams(self, browser: E2EEBrowser, spec_version: str) -> None:
        exchange = AsgiExchange(
            _build_app(),
            "POST",
            _STREAM_PATH,
            headers=browser.headers(),
            body_chunks=(browser.body("POST", _STREAM_PATH, _PLAIN),),
            spec_version=spec_version,
        )

        status, _, body = await run_to_completion(exchange)

        assert status == 200
        assert browser.open_events("POST", _STREAM_PATH, body) == ["data: " + json.dumps(_PLAIN) + "\n\n", "data: done\n\n"]

    @pytest.mark.asyncio
    async def test_the_envelope_is_opened_whatever_content_type_it_travels_under(self, browser: E2EEBrowser) -> None:
        exchange = AsgiExchange(
            _build_app(),
            "POST",
            _CHAT_PATH,
            headers=browser.headers("application/json"),
            body_chunks=(browser.body("POST", _CHAT_PATH, _PLAIN),),
        )

        _, _, body = await run_to_completion(exchange)

        assert browser.open_json("POST", _CHAT_PATH, body)["body"] == _PLAIN  # type: ignore[index]

    @pytest.mark.asyncio
    async def test_a_body_that_arrives_in_pieces_is_opened_whole(self, browser: E2EEBrowser) -> None:
        envelope = browser.body("POST", _CHAT_PATH, {"message": "x" * 5000})
        pieces = (envelope[:100], envelope[100:2000], envelope[2000:])
        exchange = AsgiExchange(_build_app(), "POST", _CHAT_PATH, headers=browser.headers(), body_chunks=pieces)

        _, _, body = await run_to_completion(exchange)

        assert browser.open_json("POST", _CHAT_PATH, body)["body"] == {"message": "x" * 5000}  # type: ignore[index]

    @pytest.mark.asyncio
    async def test_the_route_sees_headers_that_describe_the_plaintext(self, browser: E2EEBrowser) -> None:
        exchange = AsgiExchange(
            _build_app(),
            "POST",
            _CHAT_PATH,
            headers=[*browser.headers(), ("content-length", "999")],
            body_chunks=(browser.body("POST", _CHAT_PATH, _PLAIN),),
        )

        _, _, body = await run_to_completion(exchange)

        seen = browser.open_json("POST", _CHAT_PATH, body)
        assert seen["contentType"] == "application/json"  # type: ignore[index]
        assert seen["contentLength"] == str(len(json.dumps(_PLAIN)))  # type: ignore[index]

    @pytest.mark.asyncio
    async def test_the_route_knows_which_session_the_request_came_through(self, browser: E2EEBrowser) -> None:
        seen = await _post(browser, _PLAIN)

        assert seen["sessionId"] == browser.session_id

    @pytest.mark.asyncio
    async def test_the_opened_text_still_goes_through_the_sanitizer(self, browser: E2EEBrowser) -> None:
        seen = await _post(browser, {"message": "a\x00b"})

        assert seen["body"] == {"message": "ab"}

    @pytest.mark.asyncio
    async def test_any_path_of_an_e2ee_request_is_opened(self, browser: E2EEBrowser) -> None:
        app = _build_app()

        @app.post("/api/v1/unrelated")
        async def _unrelated(request: Request) -> dict[str, object]:
            return {"body": await request.json()}

        exchange = AsgiExchange(
            app,
            "POST",
            "/api/v1/unrelated",
            headers=browser.headers(),
            body_chunks=(browser.body("POST", "/api/v1/unrelated", _PLAIN),),
        )

        _, _, body = await run_to_completion(exchange)

        assert browser.open_json("POST", "/api/v1/unrelated", body) == {"body": _PLAIN}

    @pytest.mark.asyncio
    async def test_a_request_without_a_body_goes_through(self, browser: E2EEBrowser) -> None:
        app = _build_app()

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
        app = _build_app()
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
            app, "POST", path, headers=browser.headers(), body_chunks=(browser.body("POST", path, _PLAIN),), spec_version="2.3"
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
            _build_app(gate),
            "POST",
            _STREAM_PATH,
            headers=browser.headers(),
            body_chunks=(browser.body("POST", _STREAM_PATH, _PLAIN),),
        )
        exchange.start()
        try:
            assert (await exchange.next_message())["type"] == "http.response.start"
            first = await exchange.next_message()

            assert browser.open_events("POST", _STREAM_PATH, first["body"]) == ["data: " + json.dumps(_PLAIN) + "\n\n"]
            assert first["more_body"] is True
            gate.set()
            await exchange.finish()
        finally:
            await exchange.cancel()

    @pytest.mark.asyncio
    async def test_a_client_that_drops_mid_body_is_left_to_the_layer_that_answers_for_disconnects(
        self, browser: E2EEBrowser
    ) -> None:
        app = _build_app()
        app.add_middleware(MaxBodySizeMiddleware, max_size=MAX_REQUEST_BODY_BYTES)
        exchange = AsgiExchange(
            app,
            "POST",
            _CHAT_PATH,
            headers=browser.headers(),
            body_chunks=(browser.body("POST", _CHAT_PATH, _PLAIN)[:50],),
            truncated=True,
        )

        exchange.start()
        await exchange.finish()

        assert exchange.app_error is None
        assert exchange.drain() == []


class TestWhatTheMiddlewareRefuses:
    @pytest.mark.asyncio
    async def test_a_forged_envelope_never_reaches_the_route(self, browser: E2EEBrowser) -> None:
        envelope = json.loads(browser.body("POST", _CHAT_PATH, _PLAIN))
        envelope["c"] = envelope["c"][:-4] + "AAAA"
        exchange = AsgiExchange(
            _build_app(), "POST", _CHAT_PATH, headers=browser.headers(), body_chunks=(json.dumps(envelope).encode(),)
        )

        status, _, body = await run_to_completion(exchange)

        assert status == 400
        assert json.loads(body) == {"detail": "E2EE decrypt failed"}

    @pytest.mark.parametrize("body", [b'{"v": 2}', b'{"v": 1, "c": "AAAA"}', b"not json", b'["c"]'])
    @pytest.mark.asyncio
    async def test_a_body_that_is_not_an_envelope_of_this_version_is_refused(self, browser: E2EEBrowser, body: bytes) -> None:
        exchange = AsgiExchange(_build_app(), "POST", _CHAT_PATH, headers=browser.headers(), body_chunks=(body,))

        status, _, _ = await run_to_completion(exchange)

        assert status == 400

    @pytest.mark.asyncio
    async def test_plaintext_json_on_an_e2ee_session_is_refused_not_passed_on(self, browser: E2EEBrowser) -> None:
        """An E2EE session carries nothing in the clear: a plain body would let a downgrade through unnoticed."""
        exchange = AsgiExchange(
            _build_app(),
            "POST",
            _CHAT_PATH,
            headers=browser.headers("application/json"),
            body_chunks=(json.dumps(_PLAIN).encode(),),
        )

        status, _, _ = await run_to_completion(exchange)

        assert status == 400

    @pytest.mark.asyncio
    async def test_an_unknown_session_is_answered_409_before_any_handler_runs(self, browser: E2EEBrowser) -> None:
        reached: list[str] = []
        app = _build_app()

        @app.post("/api/v1/chats/tripwire")
        async def _tripwire() -> dict[str, object]:
            reached.append("handler")
            return {}

        exchange = AsgiExchange(
            app,
            "POST",
            "/api/v1/chats/tripwire",
            headers=[("content-type", "application/e2ee+json"), (E2EE_SESSION_HEADER, "no-such-session")],
            body_chunks=(browser.body("POST", "/api/v1/chats/tripwire", _PLAIN),),
        )

        status, headers, body = await run_to_completion(exchange)

        assert status == 409
        assert json.loads(body)["code"] == SESSION_UNKNOWN_CODE
        assert headers["cache-control"] == "no-store"
        assert reached == []

    @pytest.mark.asyncio
    async def test_a_request_without_a_session_header_is_not_touched(self) -> None:
        exchange = AsgiExchange(
            _build_app(),
            "POST",
            _CHAT_PATH,
            headers=[("content-type", "application/json")],
            body_chunks=(json.dumps(_PLAIN).encode(),),
        )

        status, headers, body = await run_to_completion(exchange)

        assert status == 200
        assert json.loads(body)["body"] == _PLAIN
        assert headers["content-type"] == "application/json"


class TestWhatAFrameIsBoundTo:
    """A frame opens only for the request it was sealed for, as the kind it was sealed as, and once."""

    @pytest.mark.asyncio
    async def test_a_captured_request_cannot_be_replayed(self, browser: E2EEBrowser) -> None:
        envelope = browser.body("POST", _CHAT_PATH, _PLAIN)

        first = await run_to_completion(
            AsgiExchange(_build_app(), "POST", _CHAT_PATH, headers=browser.headers(), body_chunks=(envelope,))
        )
        replay = await run_to_completion(
            AsgiExchange(_build_app(), "POST", _CHAT_PATH, headers=browser.headers(), body_chunks=(envelope,))
        )

        assert first[0] == 200
        assert replay[0] == 400

    @pytest.mark.asyncio
    async def test_a_request_sealed_for_one_path_is_refused_on_another(self, browser: E2EEBrowser) -> None:
        envelope = browser.body("POST", _CHAT_PATH, _PLAIN)

        status, _, _ = await run_to_completion(
            AsgiExchange(_build_app(), "POST", _STREAM_PATH, headers=browser.headers(), body_chunks=(envelope,))
        )

        assert status == 400

    @pytest.mark.asyncio
    async def test_a_request_sealed_for_one_method_is_refused_under_another(self, browser: E2EEBrowser) -> None:
        app = _build_app()

        @app.put(_CHAT_PATH)
        async def _put(request: Request) -> dict[str, object]:
            return await request.json()

        status, _, _ = await run_to_completion(
            AsgiExchange(
                app, "PUT", _CHAT_PATH, headers=browser.headers(), body_chunks=(browser.body("POST", _CHAT_PATH, _PLAIN),)
            )
        )

        assert status == 400

    @pytest.mark.asyncio
    async def test_a_pair_token_frame_is_not_accepted_as_a_body(self, browser: E2EEBrowser) -> None:
        frame = browser.seal(FrameKind.PAIR, "POST", _CHAT_PATH, json.dumps(_PLAIN).encode())

        status, _, _ = await run_to_completion(
            AsgiExchange(_build_app(), "POST", _CHAT_PATH, headers=browser.headers(), body_chunks=(browser.envelope(frame),))
        )

        assert status == 400

    @pytest.mark.asyncio
    async def test_a_frame_of_another_session_is_refused(self, browser: E2EEBrowser) -> None:
        other = await E2EEBrowser.connect()

        status, _, _ = await run_to_completion(
            AsgiExchange(
                _build_app(),
                "POST",
                _CHAT_PATH,
                headers=browser.headers(),
                body_chunks=(other.body("POST", _CHAT_PATH, _PLAIN),),
            )
        )

        assert status == 400


class TestPairToken:
    @pytest.mark.asyncio
    async def test_the_pair_token_is_opened_for_the_layers_below(self, browser: E2EEBrowser) -> None:
        exchange = AsgiExchange(
            _build_app(),
            "GET",
            _CHAT_PATH,
            headers=[
                (E2EE_SESSION_HEADER, browser.session_id),
                (E2EE_PAIR_CIPHERTEXT_HEADER, browser.pair_header("GET", _CHAT_PATH, "pair-token-123")),
            ],
        )

        status, _, body = await run_to_completion(exchange)

        assert status == 200
        assert browser.open_json("GET", _CHAT_PATH, body) == {"pairToken": "pair-token-123"}

    @pytest.mark.asyncio
    async def test_a_pair_token_in_the_query_string_is_not_read(self, browser: E2EEBrowser) -> None:
        exchange = AsgiExchange(
            _build_app(),
            "GET",
            _CHAT_PATH,
            headers=[(E2EE_SESSION_HEADER, browser.session_id)],
            query_string=b"e2ee_pair=" + browser.pair_header("GET", _CHAT_PATH, "pair-token-123").encode(),
        )

        _, _, body = await run_to_completion(exchange)

        assert browser.open_json("GET", _CHAT_PATH, body) == {"pairToken": None}

    @pytest.mark.asyncio
    async def test_a_forged_pair_token_is_refused(self, browser: E2EEBrowser) -> None:
        exchange = AsgiExchange(
            _build_app(),
            "GET",
            _CHAT_PATH,
            headers=[(E2EE_SESSION_HEADER, browser.session_id), (E2EE_PAIR_CIPHERTEXT_HEADER, "not-a-ciphertext")],
        )

        status, _, _ = await run_to_completion(exchange)

        assert status == 400

    @pytest.mark.asyncio
    async def test_a_pair_token_sealed_for_another_path_is_refused(self, browser: E2EEBrowser) -> None:
        exchange = AsgiExchange(
            _build_app(),
            "GET",
            _CHAT_PATH,
            headers=[
                (E2EE_SESSION_HEADER, browser.session_id),
                (E2EE_PAIR_CIPHERTEXT_HEADER, browser.pair_header("GET", "/api/v1/chats/other", "pair-token-123")),
            ],
        )

        status, _, _ = await run_to_completion(exchange)

        assert status == 400


class TestSession:
    @pytest.mark.asyncio
    async def test_a_served_request_extends_the_session(self, browser: E2EEBrowser) -> None:
        store = get_e2ee_session_store()
        before = (await store.get(browser.session_id)).expires_at  # type: ignore[union-attr]
        await asyncio.sleep(0.01)

        await _post(browser, _PLAIN)

        refreshed = await store.get(browser.session_id)
        assert refreshed is not None
        assert refreshed.expires_at > before
