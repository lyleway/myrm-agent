"""A loopback ASGI gate that serves only the credentials a test currently grants.

[INPUT]
- starlette.types::ASGIApp, Receive, Scope, Send (POS: the ASGI contract the gate wraps)

[OUTPUT]
- BearerGate: wraps an ASGI app; answers ``401`` with a ``WWW-Authenticate`` challenge to every HTTP request whose
  ``Authorization`` header is not in ``accepted`` (a set the test edits while the server runs; ``None`` in it admits
  requests that carry no header), and records each request's ``Authorization`` header and the status it was answered
  with

[POS]
Harness pytest-only helper so tests of lost, refreshed and rotated credentials run against a real server that
refuses real requests, rather than against a stubbed exception.
"""

from __future__ import annotations

from collections.abc import Iterable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

_CHALLENGE = b'Bearer realm="probe", error="invalid_token"'
_REFUSAL_BODY = b'{"error":"invalid_token"}'


class BearerGate:
    """Serve *app* only to requests whose ``Authorization`` header value is in ``accepted``."""

    def __init__(self, app: ASGIApp, accepted: Iterable[str | None] = ()) -> None:
        self._app = app
        self.accepted: set[str | None] = set(accepted)
        self.requests: list[tuple[str | None, int]] = []

    @property
    def presented(self) -> list[str | None]:
        """The ``Authorization`` header of every request so far, in arrival order (``None`` when absent)."""
        return [presented for presented, _status in self.requests]

    @property
    def refusals(self) -> int:
        return sum(1 for _presented, status in self.requests if status == 401)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        presented = next((value.decode() for name, value in scope["headers"] if name == b"authorization"), None)
        if presented in self.accepted:
            await self._app(scope, receive, self._recording(presented, send))
            return
        self.requests.append((presented, 401))
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [(b"www-authenticate", _CHALLENGE), (b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": _REFUSAL_BODY})

    def _recording(self, presented: str | None, send: Send) -> Send:
        """Record the status the wrapped app answers with, once per request."""
        recorded = False

        async def record(message: Message) -> None:
            nonlocal recorded
            if message["type"] == "http.response.start" and not recorded:
                recorded = True
                self.requests.append((presented, int(message["status"])))
            await send(message)

        return record
