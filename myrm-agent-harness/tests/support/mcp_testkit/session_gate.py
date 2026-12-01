"""A loopback ASGI gate that makes a real MCP server forget its sessions, or answer a request as a test scripts it.

[INPUT]
- starlette.types::ASGIApp, Message, Receive, Scope, Send (POS: the ASGI contract the gate wraps)
- gated_pool::GatedPool, serve_behind (POS: the production pool that reaches the served gate)
- live_server::build_probe_mcp_server (POS: the real MCP server the gate fronts by default)

[OUTPUT]
- Answer: a status with an optional JSON-RPC error body, what the gate says instead of the server
- SESSION_NOT_FOUND: the JSON-RPC error the SDK's own server answers an unknown session id with
- Seen: one request the gate saw and the status it was answered with
- SessionGate: wraps an ASGI app; ``forget`` makes the server unknown every session id it has issued so far (a request
  that carries one is answered as the test says, ``404`` in spec), ``answer_all`` answers requests as the test says,
  and ``requests`` records what the gate saw
- serve_forgetful: the probe server (or another) behind a ``SessionGate``, seen through a fresh production pool

[POS]
Harness pytest-only helper so tests of a session the server forgot (restart, deployment, idle timeout) and of the
refusals that must not be taken for it run against a real server that refuses real requests, rather than against a
stubbed exception.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from mcp.server.mcpserver import MCPServer
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tests.support.mcp_testkit.gated_pool import GatedPool, serve_behind
from tests.support.mcp_testkit.live_server import build_probe_mcp_server

_SESSION_HEADER = b"mcp-session-id"
_INVALID_REQUEST = -32600
_JSON = b"application/json"

SESSION_NOT_FOUND = (_INVALID_REQUEST, "Session not found")


@dataclass(frozen=True, slots=True)
class Answer:
    """What the gate says in place of the server: *status*, with a JSON-RPC *error* body when one is given."""

    status: int
    error: tuple[int, str] | None = None


@dataclass(frozen=True, slots=True)
class Seen:
    """One request the gate saw: its HTTP method, the JSON-RPC method of its body, the session id it carried, the status."""

    http_method: str
    rpc_method: str | None
    session_id: str | None
    status: int


class SessionGate:
    """Serve *app* until told that its sessions are gone, or that requests are to be answered some other way."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app
        self.requests: list[Seen] = []
        self._issued: list[str] = []
        self._forgotten: set[str] = set()
        self._forget_answer = Answer(404)
        self._canned: tuple[Answer, str | None] | None = None

    @property
    def sessions(self) -> list[str]:
        """The session ids the server issued, in order."""
        return list(self._issued)

    @property
    def initializations(self) -> int:
        return self.count("initialize")

    def count(self, rpc_method: str, *, status: int | None = None) -> int:
        """How many requests of one JSON-RPC method the gate saw, optionally only those answered with *status*."""
        return sum(1 for seen in self.requests if seen.rpc_method == rpc_method and status in (None, seen.status))

    def forget(self, answer: Answer) -> None:
        """The server no longer knows any session id it has issued: a request that carries one gets *answer*."""
        self._forgotten.update(self._issued)
        self._forget_answer = answer

    def answer_all(self, answer: Answer, *, rpc_method: str | None = None) -> None:
        """Answer every request (or only those of one JSON-RPC method) with *answer*, whatever the session."""
        self._canned = (answer, rpc_method)

    def pass_through(self) -> None:
        """Stop answering requests in place of the server (forgotten sessions stay forgotten)."""
        self._canned = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        http_method = scope["method"]
        session_id = next((value.decode() for name, value in scope["headers"] if name == _SESSION_HEADER), None)
        body = await _read_body(receive)
        rpc_method, request_id = _describe(body)
        answer = self._answer_for(rpc_method, session_id)
        if answer is not None:
            self.requests.append(Seen(http_method, rpc_method, session_id, answer.status))
            await _reply(send, answer, request_id)
            return
        await self._app(scope, _replaying(body, receive), self._recording(http_method, rpc_method, session_id, send))

    def _answer_for(self, rpc_method: str | None, session_id: str | None) -> Answer | None:
        if self._canned is not None and self._canned[1] in (None, rpc_method):
            return self._canned[0]
        if session_id is not None and session_id in self._forgotten:
            return self._forget_answer
        return None

    def _recording(self, http_method: str, rpc_method: str | None, session_id: str | None, send: Send) -> Send:
        """Record the status the wrapped app answers with, and any session id it issues, once per request."""
        recorded = False

        async def record(message: Message) -> None:
            nonlocal recorded
            if message["type"] == "http.response.start" and not recorded:
                recorded = True
                self.requests.append(Seen(http_method, rpc_method, session_id, int(message["status"])))
                issued = next((value.decode() for name, value in message["headers"] if name == _SESSION_HEADER), None)
                if issued is not None and issued not in self._issued:
                    self._issued.append(issued)
            await send(message)

        return record


async def _read_body(receive: Receive) -> bytes:
    chunks: list[bytes] = []
    while True:
        message = await receive()
        if message["type"] != "http.request":
            break
        chunks.append(message.get("body", b""))
        if not message.get("more_body", False):
            break
    return b"".join(chunks)


def _replaying(body: bytes, receive: Receive) -> Receive:
    """A ``receive`` that hands the wrapped app the body already read, then whatever the client does next."""
    replayed = False

    async def replay() -> Message:
        nonlocal replayed
        if not replayed:
            replayed = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return replay


def _describe(body: bytes) -> tuple[str | None, object]:
    """The JSON-RPC method and request id of a body; ``(None, None)`` for anything that is not one request."""
    try:
        payload = json.loads(body) if body else None
    except ValueError:
        return None, None
    if not isinstance(payload, dict) or not isinstance(payload.get("method"), str):
        return None, None
    return payload["method"], payload.get("id")


async def _reply(send: Send, answer: Answer, request_id: object) -> None:
    """Answer in place of the server; a JSON-RPC error carries the request's id when the answer is a success status."""
    body = b""
    if answer.error is not None:
        code, message = answer.error
        body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": request_id if answer.status < 400 else None,
                "error": {"code": code, "message": message},
            }
        ).encode()
    headers = [(b"content-length", str(len(body)).encode())]
    if body:
        headers.append((b"content-type", _JSON))
    await send({"type": "http.response.start", "status": answer.status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


@asynccontextmanager
async def serve_forgetful(
    *, server: MCPServer | None = None, stateless: bool = False
) -> AsyncIterator[GatedPool[SessionGate]]:
    """The probe server (or *server*) behind a ``SessionGate``, over streamable HTTP, seen through a fresh pool.

    A stateless server issues no session ids, so none of its requests carries one.
    """
    server = server if server is not None else build_probe_mcp_server()
    gate = SessionGate(server.streamable_http_app(stateless_http=stateless))
    async with serve_behind(gate, "streamable_http") as served:
        yield served
