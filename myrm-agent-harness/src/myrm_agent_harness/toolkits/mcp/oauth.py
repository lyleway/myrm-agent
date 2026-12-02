"""MCP OAuth 2.0 + PKCE authentication provider.

Framework-level OAuth provider that implements ``MCPAuthProvider`` Protocol.
Manages token lifecycle (acquisition, caching, refresh) for remote MCP servers
requiring OAuth authorization.

The provider itself is storage-agnostic — actual token persistence is delegated
to the business layer via ``MCPOAuthTokenStore`` Protocol callbacks.

[INPUT]
- config::MCPAuthProvider (POS: the protocol this module implements)

[OUTPUT]
- MCPOAuthProvider: OAuth auth provider for remote MCP servers; presents the stored token only to the origin it
  was granted for, keeps it through a failing token endpoint and deletes it only when the issuer rejects the
  refresh token
- server_origin_of: the origin (scheme, host, port) a token is bound to
- MCPOAuthTokenStore: Protocol for business-layer token persistence
- MCPOAuthRefreshFailure: why a refresh exchange produced no token (terminal rejection or transient outage)
- MCPOAuthToken: Token data model
- MCPOAuthConfig: Per-server OAuth configuration

[POS]
MCP OAuth 2.0 + PKCE authentication. Framework-level provider implementing
MCPAuthProvider, delegating token storage to the business layer.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import time
from base64 import urlsafe_b64encode
from dataclasses import dataclass
from typing import Literal, Protocol
from urllib.parse import urlencode, urlsplit

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

RefreshFailureKind = Literal["terminal", "transient"]

_DEFAULT_PORTS = {"http": 80, "https": 443}


def server_origin_of(url: str) -> str | None:
    """The origin (scheme, host and port) of an MCP server URL; None when the URL names no http(s) server.

    An authorization is granted to one server, so the origin is what a token is bound to. Two spellings of the
    same server (letter case, the default port, the path, a query, credentials in the URL) give the same origin.
    """
    try:
        parts = urlsplit(url.strip())
        scheme, host, port = parts.scheme.lower(), parts.hostname, parts.port
    except ValueError:
        return None
    if scheme not in _DEFAULT_PORTS or not host:
        return None
    if ":" in host:
        host = f"[{host}]"
    shown_port = "" if port in (None, _DEFAULT_PORTS[scheme]) else f":{port}"
    return f"{scheme}://{host}{shown_port}"


class MCPOAuthToken(BaseModel):
    """OAuth token data model.

    ``server_origin`` is the origin of the server the authorization was granted for (``server_origin_of``). It is
    None for a token stored before origins were recorded, which the provider binds at its first use.
    """

    access_token: str
    token_type: str = "Bearer"
    refresh_token: str | None = None
    expires_at: float | None = None
    scope: str | None = None
    server_origin: str | None = None

    @property
    def is_expired(self) -> bool:
        if self.expires_at is None:
            return False
        return time.time() >= self.expires_at - 30  # 30s safety margin


class MCPOAuthConfig(BaseModel):
    """Per-server OAuth configuration.

    Fields align with OAuth 2.1 / MCP RFC 9728 conventions.
    """

    authorization_endpoint: str = Field(..., description="OAuth authorization endpoint URL")
    token_endpoint: str = Field(..., description="OAuth token endpoint URL")
    client_id: str = Field(..., description="OAuth client ID")
    client_secret: str | None = Field(default=None, description="OAuth client secret (confidential clients)")
    scope: str | None = Field(default=None, description="OAuth scope string")
    redirect_uri: str = Field(
        default="http://127.0.0.1:0/callback",
        description="Redirect URI for authorization code flow",
    )


@dataclass(frozen=True, slots=True)
class MCPOAuthRefreshFailure:
    """Why one refresh exchange produced no token.

    ``terminal``: the issuer rejected this refresh token or client, so only the user authorizing again helps.
    ``transient``: an outage, a rate limit or a network failure; the authorization is intact and a later
    exchange can succeed.
    """

    kind: RefreshFailureKind
    detail: str = ""


class MCPOAuthTokenStore(Protocol):
    """Protocol for business-layer OAuth token persistence.

    The framework delegates all token I/O to the business layer via this
    protocol, remaining storage-agnostic (file, DB, encrypted vault, etc.).
    """

    async def get_token(self, server_name: str) -> MCPOAuthToken | None:
        """Retrieve a cached token for the given MCP server. None if absent."""
        ...

    async def save_token(self, server_name: str, token: MCPOAuthToken) -> None:
        """Persist a token for the given MCP server."""
        ...

    async def delete_token(self, server_name: str) -> None:
        """Remove the stored token for the given MCP server."""
        ...

    async def bind_server_origin(self, server_name: str, server_origin: str) -> None:
        """Record the origin a token stored without one belongs to.

        Changes nothing else, and nothing at all for a token that already has an origin or is gone: another path
        may have refreshed or replaced the token since the caller read it.
        """
        ...

    async def refresh_token_exchange(
        self, server_name: str, oauth_config: MCPOAuthConfig, refresh_token: str
    ) -> MCPOAuthToken | MCPOAuthRefreshFailure:
        """Exchange a refresh token for a new access token and persist it.

        Returns the new token, or why there is none. The implementation never deletes the stored token, and
        after a transient failure it does not contact the issuer again for a short while, so that an outage is
        not hit once per call; the provider decides what the failure means for the authorization.
        """
        ...


def generate_pkce_pair() -> tuple[str, str]:
    """Generate a PKCE code_verifier + code_challenge pair (S256).

    Returns:
        (code_verifier, code_challenge) tuple.
    """
    verifier = secrets.token_urlsafe(64)[:128]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def build_authorization_url(
    oauth_config: MCPOAuthConfig,
    state: str,
    code_challenge: str,
    redirect_uri: str,
) -> str:
    """Build the OAuth authorization URL with PKCE parameters."""
    params: dict[str, str] = {
        "response_type": "code",
        "client_id": oauth_config.client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    if oauth_config.scope:
        params["scope"] = oauth_config.scope
    return f"{oauth_config.authorization_endpoint}?{urlencode(params)}"


class MCPOAuthProvider:
    """OAuth 2.0 + PKCE authentication provider for remote MCP servers.

    Implements the ``MCPAuthProvider`` protocol. Each time headers are asked for:
    1. The token is presented only to the origin it was granted for: a server of the same name at another
       address gets nothing, and an unbound token (stored before origins were recorded) is bound to the origin
       that asks first.
    2. A stored token that has not expired is presented as it is.
    3. An expired token that has a refresh token is exchanged. If the token endpoint is merely unavailable the
       token is kept and presented as it is: an outage of the issuer must not cost the user their authorization,
       and the server may still accept the token. The next call exchanges again.
    4. The authorization ends only when the issuer rejects the refresh token, or the expired token has none, and no
       other path has stored a different token meanwhile: the stored token is deleted and nothing is presented. The
       server then refuses the request, which is how the user learns to authorize again; the interactive flow itself
       belongs to the business layer (its own UI and callback).
    """

    def __init__(
        self,
        server_name: str,
        oauth_config: MCPOAuthConfig,
        token_store: MCPOAuthTokenStore,
    ) -> None:
        self._server_name = server_name
        self._oauth_config = oauth_config
        self._token_store = token_store
        self._refusal_logged = False

    @property
    def server_name(self) -> str:
        return self._server_name

    @property
    def oauth_config(self) -> MCPOAuthConfig:
        return self._oauth_config

    async def get_auth_headers(self, server_name: str, server_url: str) -> dict[str, str]:
        """Return the OAuth ``Authorization`` header, or an empty dict once there is no authorization.

        An empty dict lets the server refuse the request, which the transport turns into the notice to authorize
        again.
        """
        token = await self._token_store.get_token(self._server_name)
        if token is None:
            return {}
        origin = server_origin_of(server_url)
        if origin is None or token.server_origin not in (None, origin):
            return self._refused(token, origin)
        if token.is_expired:
            token = await self._renewed(token)
            if token is None:
                return {}
            if token.server_origin not in (None, origin):
                # Another path stored the token of a different server while this one was being renewed.
                return self._refused(token, origin)
        if token.server_origin is None:
            await self._token_store.bind_server_origin(self._server_name, origin)
        return {"Authorization": f"{token.token_type} {token.access_token}"}

    def _refused(self, token: MCPOAuthToken, asked_by: str | None) -> dict[str, str]:
        """Present nothing; say why once, because a pooled session asks again every few seconds."""
        if not self._refusal_logged:
            self._refusal_logged = True
            logger.warning(
                "The OAuth token of MCP server '%s' is bound to %s and is not sent to %s",
                self._server_name,
                token.server_origin or "no address yet",
                asked_by or "an address that is not an http(s) URL",
            )
        return {}

    async def _renewed(self, expired: MCPOAuthToken) -> MCPOAuthToken | None:
        """The token to present in place of *expired*; None once the authorization has ended."""
        if not expired.refresh_token:
            return await self._end_authorization(expired)
        try:
            outcome = await self._token_store.refresh_token_exchange(
                self._server_name, self._oauth_config, expired.refresh_token
            )
        except Exception:
            logger.warning(
                "OAuth token refresh failed for MCP server '%s'; keeping the stored token",
                self._server_name,
                exc_info=True,
            )
            return expired
        if isinstance(outcome, MCPOAuthToken):
            return outcome
        if outcome.kind == "terminal":
            return await self._end_authorization(expired)
        logger.warning(
            "OAuth token refresh unavailable for MCP server '%s' (%s); keeping the stored token",
            self._server_name,
            outcome.detail or "no detail",
        )
        return expired

    async def _end_authorization(self, expired: MCPOAuthToken) -> MCPOAuthToken | None:
        """Delete *expired*, unless another path stored a different token since: that one is in force then."""
        current = await self._token_store.get_token(self._server_name)
        if current is None:
            return None
        if current != expired:
            return current
        await self._token_store.delete_token(self._server_name)
        logger.warning("OAuth authorization of MCP server '%s' ended; deleted the stored token", self._server_name)
        return None


__all__ = [
    "MCPOAuthConfig",
    "MCPOAuthProvider",
    "MCPOAuthRefreshFailure",
    "MCPOAuthToken",
    "MCPOAuthTokenStore",
    "build_authorization_url",
    "generate_pkce_pair",
    "server_origin_of",
]
