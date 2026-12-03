"""The app the request-side E2EE tests drive: the production order of layers over routes that show what reached them."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI, Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response, StreamingResponse

from app.middleware.e2ee import E2EEMiddleware
from app.middleware.text_sanitizer_middleware import TextSanitizerMiddleware
from tests.support.asgi_exchange import AsgiExchange, run_to_completion
from tests.support.e2ee_browser import E2EEBrowser

CHAT_PATH = "/api/v1/chats/c1"
STREAM_PATH = "/api/v1/agents/agent-stream"
PLAIN = {"message": "hello", "n": 7}


class LayerBelowE2EE(BaseHTTPMiddleware):
    """Stands in for the BaseHTTPMiddleware layers that sit between E2EE and the routes in production."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        return await call_next(request)


def build_app(stream_gate: asyncio.Event | None = None) -> FastAPI:
    app = FastAPI()

    @app.post(CHAT_PATH)
    async def _chat(request: Request) -> dict[str, object]:
        return {
            "body": await request.json(),
            "contentType": request.headers.get("content-type"),
            "contentLength": request.headers.get("content-length"),
            "pairToken": getattr(request.state, "e2ee_pair_token", None),
            "sessionId": getattr(request.state, "e2ee_session_id", None),
        }

    @app.get(CHAT_PATH)
    async def _chat_get(request: Request) -> dict[str, object]:
        return {"pairToken": getattr(request.state, "e2ee_pair_token", None)}

    @app.post(STREAM_PATH)
    async def _stream(request: Request) -> StreamingResponse:
        payload = await request.json()

        async def chunks() -> AsyncIterator[bytes]:
            yield b"data: " + json.dumps(payload).encode() + b"\n\n"
            if stream_gate is not None:
                await stream_gate.wait()
            yield b"data: done\n\n"

        return StreamingResponse(chunks(), media_type="text/event-stream")

    app.add_middleware(TextSanitizerMiddleware)
    app.add_middleware(LayerBelowE2EE)
    app.add_middleware(E2EEMiddleware)
    return app


async def post(browser: E2EEBrowser, payload: object, spec_version: str = "2.4") -> dict[str, object]:
    exchange = AsgiExchange(
        build_app(),
        "POST",
        CHAT_PATH,
        headers=browser.headers(),
        body_chunks=(browser.body("POST", CHAT_PATH, payload),),
        spec_version=spec_version,
    )
    status, _, body = await run_to_completion(exchange)
    assert status == 200
    opened = browser.open_json("POST", CHAT_PATH, body)
    assert isinstance(opened, dict)
    return opened


# Uvicorn announces 2.3; a server that implements 2.4 is the other shape a route can meet.
SPEC_VERSIONS = pytest.mark.parametrize("spec_version", ["2.3", "2.4"])
