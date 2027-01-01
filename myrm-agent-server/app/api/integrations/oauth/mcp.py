"""MCP OAuth authorization API endpoints.

Handles the OAuth 2.0 + PKCE authorization flow for remote MCP servers:
1. POST /start          — Generate auth URL, persist PKCE state and the origin of the server being authorized
2. GET  /callback       — OAuth provider redirect target; exchanges code for tokens
3. GET  /status/{state} — Check single OAuth flow completion status (polling)
4. GET  /status         — Check OAuth status for all MCP servers
5. DELETE /{name}       — Disconnect (revoke) OAuth for a server

[INPUT]
- app.api.integrations.oauth.callback_gate::admit_callback (POS: reads a redirect, admits its attempt to the exchange once)
- app.api.integrations.oauth.result_page::oauth_result_response (POS: the one place the OAuth callbacks write their HTML)
- app.services.agent.backends.mcp_oauth_store (POS: token persistence)
- myrm_agent_harness.toolkits.mcp.oauth (POS: PKCE + URL generation, server origin)

[OUTPUT]
MCP OAuth authorization API endpoints under /integrations/mcp/oauth

[POS]
MCP OAuth 2.0 + PKCE authorization flow API. Backend-driven callback flow:
user triggers auth → backend generates URL → user authorizes in browser →
OAuth provider redirects to backend GET /callback → backend exchanges code
for token (bound to the origin of the server it was authorized for) → frontend polls GET /status/{state}
to detect completion.
"""

from __future__ import annotations

import logging
import secrets
import time

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from myrm_agent_harness.toolkits.mcp.oauth import (
    MCPOAuthConfig,
    MCPOAuthToken,
    build_authorization_url,
    generate_pkce_pair,
    server_origin_of,
)
from pydantic import BaseModel, Field

from app.api.integrations.oauth.callback_gate import admit_callback
from app.api.integrations.oauth.result_page import OAuthOutcome, oauth_result_response
from app.core.utils.response_utils import success_response
from app.services.agent.backends.mcp_oauth_store import get_mcp_oauth_token_store

logger = logging.getLogger(__name__)

router = APIRouter()

_pending_auth: dict[str, dict[str, str]] = {}
_successful_auth: dict[str, float] = {}
_MAX_PENDING = 50
_EXPIRY_SECONDS = 600


def _refresh_connection_pool_auth(server_name: str) -> None:
    """Make the warm sessions of *server_name* reconnect with the token the user just granted.

    A pooled session presents the credentials it connected with, so the new token (possibly of another
    account) counts only once the session reconnects. The token is already stored, which is what the
    reconnect reads; a failure here must not fail the authorization the user just completed.
    """
    from myrm_agent_harness.toolkits.mcp.connection_manager import MCPConnectionManager

    pool = MCPConnectionManager.peek_instance()
    if pool is None:
        return
    try:
        pool.refresh_server_auth(server_name)
    except Exception:
        logger.warning("Could not reconnect the MCP sessions of '%s' after re-authorization", server_name, exc_info=True)


def _evict_expired_pending() -> None:
    """Remove pending auth entries older than 10 minutes (lazy GC)."""
    now = time.time()
    if len(_pending_auth) > _MAX_PENDING:
        expired = [k for k, v in _pending_auth.items() if now - float(v.get("created_at", "0")) > _EXPIRY_SECONDS]
        for k in expired:
            del _pending_auth[k]

    if len(_successful_auth) > _MAX_PENDING:
        expired_success = [k for k, v in _successful_auth.items() if now - v > _EXPIRY_SECONDS]
        for k in expired_success:
            del _successful_auth[k]


class MCPOAuthStartRequest(BaseModel):
    """Request to start an MCP OAuth flow."""

    server_name: str = Field(..., description="MCP server name")
    server_url: str = Field(..., description="URL of the MCP server being authorized; the token is bound to its origin")
    authorization_endpoint: str = Field(..., description="OAuth authorization endpoint")
    token_endpoint: str = Field(..., description="OAuth token endpoint")
    client_id: str = Field(..., description="OAuth client ID")
    client_secret: str | None = Field(default=None)
    scope: str | None = Field(default=None)
    redirect_uri: str = Field(
        ...,
        description="Absolute http(s) URL of this backend's OAuth callback endpoint, as registered with the provider",
    )


@router.post("/start")
async def start_mcp_oauth(body: MCPOAuthStartRequest) -> JSONResponse:
    """Start MCP OAuth authorization flow.

    Generates a PKCE code pair, persists the state, and returns the
    authorization URL for the frontend to open in a browser/popup.
    """
    server_origin = server_origin_of(body.server_url)
    if server_origin is None:
        raise HTTPException(status_code=422, detail="server_url must be an absolute http(s) URL")
    if server_origin_of(body.redirect_uri) is None:
        raise HTTPException(status_code=422, detail="redirect_uri must be an absolute http(s) URL")

    _evict_expired_pending()
    code_verifier, code_challenge = generate_pkce_pair()
    state = secrets.token_urlsafe(32)

    oauth_config = MCPOAuthConfig(
        authorization_endpoint=body.authorization_endpoint,
        token_endpoint=body.token_endpoint,
        client_id=body.client_id,
        client_secret=body.client_secret,
        scope=body.scope,
    )

    auth_url = build_authorization_url(
        oauth_config=oauth_config,
        state=state,
        code_challenge=code_challenge,
        redirect_uri=body.redirect_uri,
    )

    _pending_auth[state] = {
        "server_name": body.server_name,
        "server_origin": server_origin,
        "code_verifier": code_verifier,
        "token_endpoint": body.token_endpoint,
        "client_id": body.client_id,
        "client_secret": body.client_secret or "",
        "redirect_uri": body.redirect_uri,
        "scope": body.scope or "",
        "created_at": str(time.time()),
    }

    logger.info("MCP OAuth flow started for '%s'", body.server_name)
    return success_response(
        data={
            "authorization_url": auth_url,
            "state": state,
        }
    )


@router.get("/callback")
async def handle_mcp_oauth_callback(
    code: str = "",
    state: str = "",
    error: str | None = None,
    error_description: str | None = None,
) -> HTMLResponse:
    """Answer the provider's redirect with a result page.

    ``code`` and ``state`` default to empty so that a redirect missing either (a refusal carries no code) still
    ends on a result page rather than a framework 422. A redirect the gate admits exchanges its code using the PKCE
    code_verifier and persists the resulting tokens (encrypted); the attempt is released however that ends.
    """
    admitted = await admit_callback(
        integration="MCP",
        state=state,
        code=code,
        error=error,
        error_description=error_description,
        pending_table=_pending_auth,
        completed_table=_successful_auth,
        expiry_seconds=_EXPIRY_SECONDS,
    )
    if isinstance(admitted, HTMLResponse):
        return admitted
    pending = admitted
    try:
        server_name = pending["server_name"]
        token_data: dict[str, str] = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": pending["redirect_uri"],
            "client_id": pending["client_id"],
            "code_verifier": pending["code_verifier"],
        }
        if pending["client_secret"]:
            token_data["client_secret"] = pending["client_secret"]

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(pending["token_endpoint"], data=token_data)

            if resp.status_code != 200:
                logger.error(
                    "MCP OAuth token exchange failed for '%s': %d %s",
                    server_name,
                    resp.status_code,
                    resp.text[:300],
                )
                return oauth_result_response(OAuthOutcome.FAILED)

            result = resp.json()
            token = MCPOAuthToken(
                access_token=result["access_token"],
                token_type=result.get("token_type", "Bearer"),
                refresh_token=result.get("refresh_token"),
                expires_at=time.time() + int(result.get("expires_in") or 3600),
                scope=result.get("scope") or pending["scope"],
                server_origin=pending["server_origin"],
            )

            oauth_config = MCPOAuthConfig(
                authorization_endpoint="",
                token_endpoint=pending["token_endpoint"],
                client_id=pending["client_id"],
                client_secret=pending["client_secret"] or None,
            )
            store = get_mcp_oauth_token_store()
            await store.save_token_with_config(server_name, token, oauth_config)

            from hashlib import sha256

            from app.services.approvals.connector_binding import invalidate_connector_approvals

            fingerprint = sha256(
                f"{pending.get('server_origin', '')}|{token.scope or ''}|{token.token_type}".encode()
            ).hexdigest()[:16]
            await invalidate_connector_approvals(server_name, account_fingerprint=fingerprint)

            _successful_auth[state] = time.time()

            _refresh_connection_pool_auth(server_name)
            logger.info("MCP OAuth completed for '%s'", server_name)
            return oauth_result_response(OAuthOutcome.SUCCESS)

    except httpx.HTTPError as exc:
        logger.error("MCP OAuth token exchange network error: %s", exc)
        return oauth_result_response(OAuthOutcome.UNREACHABLE)
    except Exception:
        logger.exception("MCP OAuth callback failed for '%s'", pending.get("server_name"))
        return oauth_result_response(OAuthOutcome.FAILED)
    finally:
        _pending_auth.pop(state, None)


@router.get("/status/{state}")
async def check_mcp_oauth_state_status(state: str) -> JSONResponse:
    """Check if a specific OAuth state has successfully completed."""
    if state in _successful_auth:
        return success_response(data={"status": "success"})
    if state in _pending_auth:
        return success_response(data={"status": "pending"})
    return success_response(data={"status": "expired_or_invalid"})


@router.get("/status")
async def get_mcp_oauth_status() -> JSONResponse:
    """Return OAuth connection status for all MCP servers.

    A server needs re-authorization when its stored token can no longer be renewed, or when the connection
    pool saw it refuse the credentials it was given (an HTTP 401), including a server that has no token
    left at all.
    """
    from myrm_agent_harness.toolkits.mcp.connection_manager import MCPConnectionManager

    statuses = await get_mcp_oauth_token_store().get_all_statuses()
    pool = MCPConnectionManager.peek_instance()
    if pool is not None:
        for name in pool.servers_needing_authorization():
            entry = statuses.setdefault(name, {"connected": False, "reauth_required": True, "scope": None})
            entry["reauth_required"] = True
    return success_response(data=statuses)


@router.delete("/{server_name}")
async def disconnect_mcp_oauth(server_name: str) -> JSONResponse:
    """Disconnect (delete) OAuth tokens for an MCP server."""
    from app.services.approvals.connector_binding import invalidate_connector_approvals

    store = get_mcp_oauth_token_store()
    await store.delete_token(server_name)
    await invalidate_connector_approvals(server_name, force_all=True)
    logger.info("MCP OAuth disconnected for '%s'", server_name)
    return success_response(data={"server_name": server_name, "connected": False})
