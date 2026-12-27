"""What the tests of the terminal API have in common: the program on a terminal, the app that serves it, the frames read.

[INPUT]
- app.api.terminal::router (POS: the routes under test)
- app.services.terminal (POS: the registry the routes use, replaced by one the test owns)

[OUTPUT]
- PREFIX: where the terminal routes are mounted
- program_launch: the launch of a program that answers each line it is given
- serve_terminals_from: point the terminal routes at a registry the test owns, on a machine that allows terminals
- terminal_client: a client of the routes on a machine that allows terminals
- open_session, stream, read_until, read_exit, closed_with: what a client does and sees

[POS]
Shared by ``tests/api/terminal``. The terminals are real pseudo terminals; the program on them, the user and the trust zone
of a connection are the test's.
"""

from __future__ import annotations

import dataclasses
import importlib
import json
import os
import sys
import tempfile
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import cast

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient, WebSocketTestSession
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.terminal import router as terminal_router
from app.platform_utils.deployment_capabilities import get_deployment_capabilities
from app.services.terminal import availability
from app.services.terminal.launch import Launch
from app.services.terminal.manager import TerminalManager

# Not ``import app.api.terminal.router``: the package exports its ``router`` object under the same name, so the
# attribute lookup would find that object and not the module.
_router_module = importlib.import_module("app.api.terminal.router")
_stream_module = importlib.import_module("app.api.terminal.stream")

PREFIX = "/api/v1/terminal"

# A program that answers each line it is given, reports its window size when that changes, and ends on ``quit``. It
# never outlives a broken test: the alarm ends it.
_PROGRAM = """
import os, signal, sys
signal.alarm(60)
def report(*_):
    size = os.get_terminal_size()
    print(f"size:{size.columns}x{size.lines}", flush=True)
signal.signal(signal.SIGWINCH, report)
print("ready", flush=True)
for line in sys.stdin:
    text = line.strip()
    if text == "quit":
        sys.exit(7)
    print(f"got:{text}", flush=True)
"""


class _UserMiddleware:
    """Stands in for the authentication middlewares.

    The ``x-test-user`` header names the user (``alice`` without one) and ``x-test-zone`` the trust zone the connection
    came from (``local_trusted`` without one; ``unknown`` leaves the zone unset, as a connection the middleware did not
    describe would be).
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            headers = dict(scope["headers"])
            state = scope.setdefault("state", {})
            state["user_id"] = headers.get(b"x-test-user", b"alice").decode()
            zone = headers.get(b"x-test-zone", b"local_trusted").decode()
            if zone != "unknown":
                state["trust_zone"] = zone
        await self.app(scope, receive, send)


async def program_launch(chat_id: str | None) -> Launch:
    return Launch(
        argv=(sys.executable, "-u", "-c", _PROGRAM),
        cwd=Path(tempfile.gettempdir()),
        env={"PATH": os.environ.get("PATH", "")},
    )


def serve_terminals_from(manager: TerminalManager, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the terminal routes use ``manager`` and ``program_launch``, on a machine that allows terminals."""
    monkeypatch.setattr(_router_module, "terminal_manager", lambda: manager)
    monkeypatch.setattr(_stream_module, "terminal_manager", lambda: manager)
    monkeypatch.setattr(_router_module, "shell_launch", program_launch)
    monkeypatch.setattr(
        availability,
        "get_deployment_capabilities",
        lambda: dataclasses.replace(get_deployment_capabilities(), allows_interactive_terminal=True),
    )


@contextmanager
def terminal_client(manager: TerminalManager, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """A client of the terminal routes, on a machine that allows terminals, served by ``manager`` and ``program_launch``."""
    serve_terminals_from(manager, monkeypatch)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await manager.close_all()

    app = FastAPI(lifespan=lifespan)
    app.include_router(terminal_router, prefix=PREFIX)
    app.add_middleware(_UserMiddleware)
    with TestClient(app) as test_client:
        yield test_client


def open_session(client: TestClient, user: str = "alice", **fields: object) -> dict[str, object]:
    response = client.post(f"{PREFIX}/sessions", json=fields, headers={"x-test-user": user})
    assert response.status_code == 201, response.text
    return cast("dict[str, object]", response.json())


def stream(client: TestClient, session_id: str, user: str = "alice") -> WebSocketTestSession:
    return client.websocket_connect(f"{PREFIX}/sessions/{session_id}/stream", headers={"x-test-user": user})


def read_until(ws: WebSocketTestSession, marker: bytes) -> bytes:
    """The output up to the frame that completes ``marker``; fails when the stream ends or says something else first."""
    seen = b""
    while marker not in seen:
        message = ws.receive()
        assert message["type"] == "websocket.send", f"stream ended before {marker!r}: {message}"
        assert "bytes" in message and message["bytes"] is not None, f"unexpected text {message.get('text')!r}"
        seen += message["bytes"]
    return seen


def read_exit(ws: WebSocketTestSession) -> dict[str, object]:
    """Skip the output until the text frame that reports the end; the stream closes normally right after it."""
    while True:
        message = ws.receive()
        assert message["type"] == "websocket.send", f"no exit frame: {message}"
        if message.get("text") is not None:
            frame = cast("dict[str, object]", json.loads(message["text"]))
            closing = ws.receive()
            assert closing == {"type": "websocket.close", "code": 1000, "reason": ""}
            return frame


def closed_with(ws: WebSocketTestSession) -> int:
    message = ws.receive()
    assert message["type"] == "websocket.close", message
    return int(message["code"])
