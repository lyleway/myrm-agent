"""Google Workspace OAuth 2.0 + PKCE authorization flow.

[INPUT]
- app.api.integrations.oauth.callback_gate::admit_callback (POS: reads a redirect, admits its attempt to the exchange once)
- app.api.integrations.oauth.google_workspace_flow (POS: PKCE state, scopes, redirect URI, skill enablement)
- app.api.integrations.oauth.result_page::oauth_result_response (POS: the one place the OAuth callbacks write their HTML)
- app.services.integrations.oauth_store (POS: encrypted oauthCredentials persistence)
- myrm_agent_harness.toolkits.mcp.oauth::generate_pkce_pair (POS: PKCE pair for /start)

[OUTPUT]
Google Workspace OAuth API under /integrations/google-workspace/oauth

[POS]
HTTP routes for Calendar/Gmail/Drive OAuth connect. Delegates flow helpers to
google_workspace_flow; persists issuer google_workspace into UserConfig
oauthCredentials (tokens only; client_id/secret stay in server settings).
"""

from __future__ import annotations

import logging
import secrets
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from myrm_agent_harness.toolkits.mcp.oauth import generate_pkce_pair
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.integrations.oauth import google_workspace_flow as flow
from app.api.integrations.oauth.callback_gate import admit_callback
from app.api.integrations.oauth.result_page import OAuthOutcome, oauth_result_response
from app.core.utils.response_utils import success_response
from app.database.connection import get_db
from app.services.agent.oauth_refresher import GOOGLE_WORKSPACE_ISSUER
from app.services.integrations.oauth_store import (
    decrypt_oauth_credentials,
    delete_oauth_credential,
    google_workspace_write_enabled,
    is_oauth_issuer_connected,
    load_oauth_credentials_row,
    upsert_oauth_credential,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# Module-level names for the flow's shared state and skill hook: the routes use them directly, and the tests clear
# the tables and replace the hook under the same names.
_pending_auth = flow.pending_auth
_successful_auth = flow.successful_auth
_successful_auth_meta = flow.successful_auth_meta
_maybe_enable_google_workspace_skill = flow.maybe_enable_google_workspace_skill


@router.get("/config")
async def get_google_workspace_oauth_config(request: Request) -> JSONResponse:
    """Return whether server-side Google OAuth client credentials are configured."""
    base = await flow.resolve_oauth_base_url(request)
    return success_response(
        data={
            "configured": flow.oauth_configured(),
            "issuer": GOOGLE_WORKSPACE_ISSUER,
            "callback_path": flow.callback_path(),
            "redirect_uri": flow.build_redirect_uri(base),
        }
    )


@router.post("/start")
async def start_google_workspace_oauth(request: Request) -> JSONResponse:
    """Start Google Workspace OAuth authorization flow."""
    flow.require_oauth_configured()
    flow.evict_expired_pending()

    tier = "readonly"
    try:
        payload = await request.json()
        if isinstance(payload, dict):
            tier = flow.GoogleWorkspaceOAuthStartBody.model_validate(payload).tier
    except Exception:
        tier = "readonly"

    code_verifier, code_challenge = generate_pkce_pair()
    state = secrets.token_urlsafe(32)
    redirect_uri = flow.build_redirect_uri(await flow.resolve_oauth_base_url(request))
    scope = flow.scopes_for_tier(tier)

    _pending_auth[state] = {
        "code_verifier": code_verifier,
        "redirect_uri": redirect_uri,
        "created_at": str(time.time()),
        "tier": tier,
    }

    auth_url = flow.build_google_auth_url(
        state=state,
        code_challenge=code_challenge,
        redirect_uri=redirect_uri,
        scope=scope,
    )
    logger.info("Google Workspace OAuth flow started (tier=%s)", tier)
    return success_response(data={"authorization_url": auth_url, "state": state, "tier": tier})


@router.get("/callback")
async def handle_google_workspace_oauth_callback(
    code: str = "",
    state: str = "",
    db: AsyncSession = Depends(get_db),
    error: str | None = None,
    error_description: str | None = None,
) -> HTMLResponse:
    """Answer the provider's redirect with a result page.

    ``code`` and ``state`` default to empty so that a redirect missing either (a refusal carries no code) still
    ends on a result page rather than a framework 422. A redirect the gate admits exchanges its code for tokens and
    persists the credentials; the attempt is released however that ends.
    """
    admitted = await admit_callback(
        integration="Google",
        state=state,
        code=code,
        error=error,
        error_description=error_description,
        pending_table=_pending_auth,
        completed_table=_successful_auth,
        expiry_seconds=flow.EXPIRY_SECONDS,
    )
    if isinstance(admitted, HTMLResponse):
        return admitted
    pending = admitted
    try:
        token_data: dict[str, str] = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": pending["redirect_uri"],
            "client_id": flow.client_id(),
            "client_secret": flow.client_secret(),
            "code_verifier": pending["code_verifier"],
        }

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(flow.GOOGLE_TOKEN_ENDPOINT, data=token_data)

        if resp.status_code != 200:
            logger.error("Google OAuth token exchange failed: %d %s", resp.status_code, resp.text[:300])
            return oauth_result_response(OAuthOutcome.FAILED)

        result = resp.json()
        access_token = result.get("access_token")
        if not access_token:
            logger.error("Google OAuth token response carried no access_token")
            return oauth_result_response(OAuthOutcome.FAILED)

        refresh_token = result.get("refresh_token")
        if not refresh_token:
            logger.warning("Google OAuth completed without refresh_token — token refresh will not work")

        expires_in = int(result.get("expires_in", 3600))
        scope = str(result.get("scope") or flow.GOOGLE_WORKSPACE_SCOPES)
        user_id = await flow.fetch_google_user_id(str(access_token))

        await upsert_oauth_credential(
            db,
            GOOGLE_WORKSPACE_ISSUER,
            {
                "token": str(access_token),
                "refresh_token": refresh_token or "",
                "token_url": flow.GOOGLE_TOKEN_ENDPOINT,
                "user_id": user_id,
                "scope": scope,
                "expires_at": time.time() + expires_in,
            },
        )
        from app.services.approvals.connector_binding import invalidate_connector_approvals

        await invalidate_connector_approvals(GOOGLE_WORKSPACE_ISSUER, account_fingerprint=user_id or "")

        try:
            skill_auto_enabled, skill_was_user_disabled = await _maybe_enable_google_workspace_skill()
        except Exception as exc:
            skill_auto_enabled, skill_was_user_disabled = False, False
            logger.warning("Failed to enable the Google Workspace skill after OAuth: %s", exc)

        try:
            from app.services.wiki.source_sync.defaults import maybe_enable_wiki_gmail_on_google_connect

            wiki_gmail_enabled = await maybe_enable_wiki_gmail_on_google_connect(respect_existing_config=True)
        except Exception as exc:
            wiki_gmail_enabled = False
            logger.warning("Failed to enable wiki Gmail sync after Google OAuth: %s", exc)

        _successful_auth[state] = time.time()
        _successful_auth_meta[state] = {
            "skill_auto_enabled": skill_auto_enabled,
            "skill_was_user_disabled": skill_was_user_disabled,
        }
        logger.info(
            "Google Workspace OAuth completed for user '%s' (skill_auto_enabled=%s, wiki_gmail_enabled=%s)",
            user_id or "(unknown)",
            skill_auto_enabled,
            wiki_gmail_enabled,
        )
        return oauth_result_response(OAuthOutcome.SUCCESS)

    except httpx.HTTPError as exc:
        logger.error("Google OAuth token exchange network error: %s", exc)
        return oauth_result_response(OAuthOutcome.UNREACHABLE)
    except Exception:
        logger.exception("Google OAuth callback failed")
        return oauth_result_response(OAuthOutcome.FAILED)
    finally:
        _pending_auth.pop(state, None)


@router.get("/status/{state}")
async def check_google_workspace_oauth_state_status(state: str) -> JSONResponse:
    """Check if a specific OAuth state has successfully completed."""
    if state in _successful_auth:
        meta = _successful_auth_meta.get(state, {})
        return success_response(
            data={
                "status": "success",
                "skill_auto_enabled": bool(meta.get("skill_auto_enabled")),
                "skill_was_user_disabled": bool(meta.get("skill_was_user_disabled")),
            }
        )
    if state in _pending_auth:
        return success_response(data={"status": "pending"})
    return success_response(data={"status": "expired_or_invalid"})


@router.get("/status")
async def get_google_workspace_oauth_status(db: AsyncSession = Depends(get_db)) -> JSONResponse:
    """Return connection status for Google Workspace OAuth."""
    if not await is_oauth_issuer_connected(db, GOOGLE_WORKSPACE_ISSUER):
        return success_response(
            data={
                "issuer": GOOGLE_WORKSPACE_ISSUER,
                "connected": False,
                "write_enabled": False,
                "user_id": None,
                "scope": None,
                "expires_at": None,
            }
        )

    row = await load_oauth_credentials_row(db)
    if row is None:
        raise HTTPException(status_code=503, detail="Google Workspace OAuth state inconsistent")

    credentials = decrypt_oauth_credentials(row.config_value, row.is_encrypted)
    cred_val = credentials.get(GOOGLE_WORKSPACE_ISSUER)
    if not isinstance(cred_val, dict):
        return success_response(
            data={
                "issuer": GOOGLE_WORKSPACE_ISSUER,
                "connected": False,
                "write_enabled": False,
                "user_id": None,
                "scope": None,
                "expires_at": None,
            }
        )

    scope = cred_val.get("scope")
    return success_response(
        data={
            "issuer": GOOGLE_WORKSPACE_ISSUER,
            "connected": True,
            "write_enabled": google_workspace_write_enabled(scope),
            "user_id": cred_val.get("user_id"),
            "scope": scope,
            "expires_at": cred_val.get("expires_at"),
        }
    )


@router.delete("")
async def disconnect_google_workspace_oauth(db: AsyncSession = Depends(get_db)) -> JSONResponse:
    """Disconnect Google Workspace OAuth credentials."""
    from app.services.approvals.connector_binding import invalidate_connector_approvals

    deleted = await delete_oauth_credential(db, GOOGLE_WORKSPACE_ISSUER)
    if not deleted:
        raise HTTPException(status_code=404, detail="Google Workspace is not connected")
    await invalidate_connector_approvals(GOOGLE_WORKSPACE_ISSUER, force_all=True)
    logger.info("Google Workspace OAuth disconnected")
    return success_response(data={"issuer": GOOGLE_WORKSPACE_ISSUER, "connected": False})
