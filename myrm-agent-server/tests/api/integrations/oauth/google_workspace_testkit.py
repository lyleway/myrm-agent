"""Stand-ins for the Google token endpoint and its authorization attempts, and the plain result page a callback's answer
is compared with, shared by the Google Workspace OAuth route tests."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

from app.api.integrations.oauth.google_workspace_flow import pending_auth
from app.api.integrations.oauth.result_page import OAuthOutcome, oauth_result_response

API_PREFIX = "/api/v1/integrations/google-workspace/oauth"


def plain_page(outcome: OAuthOutcome) -> bytes:
    """The page for *outcome* with nothing of its own under it: status codes, provider answers and error text stay in the log."""
    return bytes(oauth_result_response(outcome).body)


def register_attempt(state: str = "s") -> str:
    """Record an authorization attempt that was started under *state*, and return *state*."""
    pending_auth[state] = {"code_verifier": "v" * 43, "redirect_uri": "http://localhost/cb", "created_at": str(time.time())}
    return state


def google_token_response(body: dict[str, object] | None = None, *, status: int = 200) -> MagicMock:
    """An answer of the token endpoint; ``None`` makes its body unreadable as JSON."""
    response = MagicMock(status_code=status, text="invalid_grant")
    if body is None:
        response.json.side_effect = ValueError("not JSON")
    else:
        response.json.return_value = body
    return response


@contextmanager
def google_token_endpoint(post: Callable[..., Awaitable[MagicMock]], *, skill: AsyncMock | None = None) -> Iterator[AsyncMock]:
    """Run the code exchange against *post* as the token endpoint, with a fake userinfo lookup and credential store.

    *skill* stands in for enabling the Google Workspace skill (by default it enables it). Yields the credential
    upsert the exchange saves to.
    """
    userinfo = MagicMock(status_code=200)
    userinfo.json.return_value = {"email": "user@example.com"}
    client = AsyncMock()
    client.post = AsyncMock(side_effect=post)
    client.get = AsyncMock(return_value=userinfo)
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)
    upsert = AsyncMock()
    with (
        patch("app.api.integrations.oauth.google_workspace.httpx.AsyncClient", return_value=client),
        patch("app.api.integrations.oauth.google_workspace.upsert_oauth_credential", upsert),
        patch(
            "app.api.integrations.oauth.google_workspace._maybe_enable_google_workspace_skill",
            skill if skill is not None else AsyncMock(return_value=(True, False)),
        ),
    ):
        yield upsert
