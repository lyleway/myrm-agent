"""Refresh WebUI session cookies on activity for remote-exposed admission paths.

[INPUT]
- app.remote_access.trust_zone::TrustZone (POS: admission path / trust zone resolution; REMOTE_EXPOSED marks the requests that slide)
- app.services.webui.access_policy::resolve_webui_session_username (POS: WebUI 访问策略; re-verifies the request's own cookie against the current signing key)
- app.services.webui.session (POS: WebUI browser session signing; the cookie contract and the signed session payload)

[OUTPUT]
- SessionIdleMiddleware: sets a freshly signed session cookie on a remote-exposed response only when the cookie the request came with is still valid

[POS]
Sliding idle timeout for remote-exposed WebUI sessions; only a session that is still valid slides.
"""

from __future__ import annotations

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from app.remote_access.trust_zone import TrustZone
from app.services.webui.access_policy import resolve_webui_session_username
from app.services.webui.session import (
    REMOTE_IDLE_TTL_SECONDS,
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    create_session_value,
)


def _request_uses_https(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return forwarded == "https"


class SessionIdleMiddleware(BaseHTTPMiddleware):
    """Slide remote WebUI session expiry on each authenticated request."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        session_username = getattr(request.state, "session_username", None)
        trust_zone = getattr(request.state, "trust_zone", None)
        if not session_username or trust_zone != TrustZone.REMOTE_EXPOSED.value:
            return response

        # A revocation (the signing key rotating) that lands while the request runs must not be undone by signing a fresh
        # cookie from the username admitted at the start, so the cookie the request came with is checked again against the
        # current key. The idle window is not applied again: it was enforced at admission, and a request let in then that
        # ran long still counts as activity.
        if resolve_webui_session_username(request.headers) is None:
            return response

        refreshed = create_session_value(session_username)
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=refreshed,
            max_age=min(SESSION_TTL_SECONDS, REMOTE_IDLE_TTL_SECONDS),
            httponly=True,
            samesite="lax",
            secure=_request_uses_https(request),
            path="/",
        )
        return response


__all__ = ["SessionIdleMiddleware"]
