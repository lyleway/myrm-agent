"""What the tests of the session worktree API have in common: the app that serves it and the connection a request comes from.

[INPUT]
- tests.support.minimal_app::build_minimal_app (POS: the routes under test, with the application's error handlers)

[OUTPUT]
- PREFIX: where the routes are mounted
- ZoneMiddleware: the stand-in for the authentication middleware that says where a connection came from
- build_app: the routes behind that stand-in
- details_of / reason_of: the details of an error answer, and its machine-readable reason

[POS]
Shared by ``tests/api/session_worktrees``. The ``x-test-zone`` header names the trust zone the connection came from
(``local_trusted`` without one; ``unknown`` leaves the zone unset, as a connection the middleware did not describe would be).
"""

from __future__ import annotations

from fastapi import FastAPI
from starlette.types import ASGIApp, Receive, Scope, Send

from tests.support.minimal_app import build_minimal_app

PREFIX = "/api/v1/session-worktrees"


class ZoneMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            zone = dict(scope["headers"]).get(b"x-test-zone", b"local_trusted").decode()
            if zone != "unknown":
                scope.setdefault("state", {})["trust_zone"] = zone
        await self.app(scope, receive, send)


def build_app() -> FastAPI:
    app = build_minimal_app("session_worktrees")
    app.add_middleware(ZoneMiddleware)
    return app


def details_of(body: dict[str, object]) -> list[dict[str, str]]:
    """The details of an error answer: ``field`` and ``issue`` pairs. The application answers a 404 with the envelope
    itself and every other refusal with it under ``detail``."""
    envelope = body.get("detail")
    error = (envelope if isinstance(envelope, dict) else body).get("error")
    details = error.get("details") if isinstance(error, dict) else None
    return [detail for detail in details if isinstance(detail, dict)] if isinstance(details, list) else []


def reason_of(body: dict[str, object]) -> str | None:
    """The machine-readable reason an error answer carries: the ``issue`` of its ``reason`` detail."""
    return next((detail["issue"] for detail in details_of(body) if detail.get("field") == "reason"), None)
