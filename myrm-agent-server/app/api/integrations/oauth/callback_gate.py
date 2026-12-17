"""The entry gate of the OAuth authorization callbacks.

[INPUT]
- app.api.integrations.oauth.result_page::oauth_result_response (POS: the one place the OAuth callbacks write their HTML)

[OUTPUT]
- admit_callback: decides what one redirect means: the page to answer with, or the pending record whose code exchange may begin
- Pending, EXCHANGING: the record a flow keeps per attempt, and the marker the gate sets on it

[POS]
Shared by the MCP and Google Workspace callbacks so both read a redirect the same way: ``state`` decides first, a provider
error ends the attempt, and an attempt is admitted to the code exchange exactly once. The attempt stays in the pending
table until its exchange has ended, so ``GET /status/{state}`` keeps saying ``pending`` while the code is at the token
endpoint; a repeated redirect that arrives meanwhile waits for that exchange and answers with its outcome.
"""

from __future__ import annotations

import asyncio
import logging
import time

from fastapi.responses import HTMLResponse

from app.api.integrations.oauth.result_page import OAuthOutcome, oauth_result_response

logger = logging.getLogger(__name__)

Pending = dict[str, str]

# Set on the pending record when its attempt is admitted to the code exchange; a repeated redirect then finds it taken.
EXCHANGING = "exchanging"

# A repeated redirect waits at most this long for the running exchange to settle, looking at the tables every poll
# interval. Each phase of the token request (connect, send, read) is capped at 15 s, so an exchange stuck in one phase
# ends inside the limit; one that crawls through several can outlast it, and its repeat then sees the expired page.
_WAIT_LIMIT_SECONDS = 30.0
_WAIT_POLL_SECONDS = 0.05


async def _await_exchange(state: str, pending_table: dict[str, Pending], completed_table: dict[str, float]) -> HTMLResponse:
    """Answer a repeated redirect with the outcome of the running exchange, so its tab agrees with ``/status``."""
    deadline = time.monotonic() + _WAIT_LIMIT_SECONDS
    while state in pending_table and time.monotonic() < deadline:
        await asyncio.sleep(_WAIT_POLL_SECONDS)
    return oauth_result_response(OAuthOutcome.SUCCESS if state in completed_table else OAuthOutcome.EXPIRED)


async def admit_callback(
    *,
    integration: str,
    state: str,
    code: str,
    error: str | None,
    error_description: str | None,
    pending_table: dict[str, Pending],
    completed_table: dict[str, float],
    expiry_seconds: int,
) -> HTMLResponse | Pending:
    """Decide what one redirect means.

    Reading the record and marking it taken have no await between them, so exactly one of any number of concurrent
    redirects for an attempt is admitted.
    """
    if state in completed_table:
        return oauth_result_response(OAuthOutcome.SUCCESS)
    pending = pending_table.get(state)
    if pending is None:
        return oauth_result_response(OAuthOutcome.EXPIRED)
    if EXCHANGING in pending:
        return await _await_exchange(state, pending_table, completed_table)
    if time.time() - float(pending.get("created_at", "0")) > expiry_seconds:
        del pending_table[state]
        return oauth_result_response(OAuthOutcome.EXPIRED)

    if error:
        del pending_table[state]
        logger.warning("%s OAuth provider ended the authorization: %r", integration, error[:200])
        return oauth_result_response(OAuthOutcome.DENIED, detail=error_description)
    if not code:
        del pending_table[state]
        logger.warning("%s OAuth redirect carried neither a code nor an error", integration)
        return oauth_result_response(OAuthOutcome.FAILED)

    pending[EXCHANGING] = "1"
    return pending
