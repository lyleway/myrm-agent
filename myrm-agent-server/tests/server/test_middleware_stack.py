"""Where the revocation guard sits in the middleware stack the server registers."""

from __future__ import annotations

from fastapi import FastAPI

from app.middleware.revocation_guard import RevocationGuardMiddleware
from app.server.middlewares import register_middlewares


def test_the_guard_is_registered_once_and_last_so_it_is_the_outermost_middleware() -> None:
    app = FastAPI()

    register_middlewares(app)

    classes: list[object] = [middleware.cls for middleware in app.user_middleware]
    assert classes.count(RevocationGuardMiddleware) == 1
    # Starlette lists the middleware added last first, and that one is entered first.
    assert classes[0] is RevocationGuardMiddleware
