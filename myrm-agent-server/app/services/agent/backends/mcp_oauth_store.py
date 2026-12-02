"""MCP OAuth token store — encrypted DB persistence.

Business-layer implementation of the harness ``MCPOAuthTokenStore`` protocol.
Stores MCP OAuth tokens in the ``UserConfig`` table under the key
``mcpOAuthTokens``, encrypted via ``ConfigEncryptionService``.

Supports concurrent-safe token refresh: lock-per-server prevents Refresh
Token Rotation lockout, and a global persist lock serializes read-modify-write
of the shared token dict across servers (agent startup refreshes many servers
concurrently). A refresh that fails is reported as a terminal rejection or a
transient outage, and after an outage the token endpoint is left alone for a
while. Every token carries the origin of the server it was granted for; a token stored before origins were
recorded gets the origin of the first server that uses it.

[INPUT]
- myrm_agent_harness.toolkits.mcp.oauth (POS: MCPOAuthTokenStore protocol)
- app.database (POS: DB session + UserConfig ORM model)
- app.services.config.encryption (POS: encryption service)
- app.services.integrations.oauth_store (POS: oauthCredentials 加密读写、共享行锁与加密写回原语)
- app.services.agent.oauth_token_policy (POS: refresh-failure classification and the shared transient cooldown)

[OUTPUT]
- DatabaseMCPOAuthTokenStore: concrete MCPOAuthTokenStore for DB persistence

[POS]
MCP OAuth token encrypted persistence. Implements framework MCPOAuthTokenStore
protocol with AES-256-GCM encryption, stampede-safe token refresh, typed refresh
failures with an outage cooldown, and cross-server atomic writes.
"""

from __future__ import annotations

import asyncio
import logging
import time

import httpx
from myrm_agent_harness.toolkits.mcp.oauth import (
    MCPOAuthConfig,
    MCPOAuthRefreshFailure,
    MCPOAuthToken,
)
from sqlalchemy import select

from app.database.connection import get_session
from app.database.models import UserConfig
from app.services.agent.oauth_token_policy import TRANSIENT_REFRESH_COOLDOWN_S, classify_refresh_failure
from app.services.integrations.oauth_store import (
    decrypt_oauth_credentials,
    persist_credentials_locked,
)

logger = logging.getLogger(__name__)

_CONFIG_KEY = "mcpOAuthTokens"

_refresh_locks: dict[str, asyncio.Lock] = {}

# Server name -> monotonic deadline before which its token endpoint is not asked again after a
# transient failure. Read and written under the server's refresh lock.
_retry_not_before: dict[str, float] = {}

# Serializes read-modify-write of the shared token dict across servers.
# Per-server ``_refresh_locks`` cannot prevent cross-server lost updates when
# multiple servers refresh concurrently (e.g. agent startup after expiry).
_persist_lock = asyncio.Lock()


def _parse_token(entry: dict[str, object]) -> MCPOAuthToken:
    """The token of a stored entry (its ``_``-prefixed keys hold the OAuth config); raises on a malformed entry."""
    return MCPOAuthToken.model_validate({key: value for key, value in entry.items() if not key.startswith("_")})


def _json_or_none(response: httpx.Response) -> object:
    try:
        return response.json()
    except ValueError:
        return None


class DatabaseMCPOAuthTokenStore:
    """Encrypted DB-backed MCP OAuth token store.

    All tokens for all MCP servers are stored under a single ``UserConfig``
    row (key=``mcpOAuthTokens``) as a dict[server_name → token_dict],
    encrypted at rest.
    """

    async def _load_tokens(self) -> dict[str, object]:
        async with get_session() as db:
            row = (await db.execute(select(UserConfig).where(UserConfig.config_key == _CONFIG_KEY))).scalars().first()
            if not row:
                return {}
            return decrypt_oauth_credentials(row.config_value, row.is_encrypted)

    async def _save_tokens(self, tokens: dict[str, object]) -> None:
        async with get_session() as db:
            row = (await db.execute(select(UserConfig).where(UserConfig.config_key == _CONFIG_KEY))).scalars().first()
            await persist_credentials_locked(db, row, tokens, config_key=_CONFIG_KEY)

    async def get_token(self, server_name: str) -> MCPOAuthToken | None:
        tokens = await self._load_tokens()
        data = tokens.get(server_name)
        if not data or not isinstance(data, dict):
            return None
        try:
            return _parse_token(data)
        except ValueError:
            logger.warning("Corrupt MCP OAuth token for '%s', ignoring", server_name)
            return None

    async def save_token(self, server_name: str, token: MCPOAuthToken) -> None:
        """Persist a token for the given MCP server.

        Skips the write when the server was removed concurrently, so an
        in-flight refresh cannot resurrect a disconnected server.
        """
        async with _persist_lock:
            tokens = await self._load_tokens()
            if server_name not in tokens:
                # The server was disconnected while the refresh request was in
                # flight; drop the write-back to keep the disconnect effective.
                return
            entry = tokens.get(server_name)
            existing_config = entry.get("_oauth_config") if isinstance(entry, dict) else None
            data = token.model_dump()
            if existing_config:
                data["_oauth_config"] = existing_config
            tokens[server_name] = data
            await self._save_tokens(tokens)
        logger.info("Saved MCP OAuth token for '%s'", server_name)

    async def save_token_with_config(self, server_name: str, token: MCPOAuthToken, oauth_config: MCPOAuthConfig) -> None:
        """Persist token together with the OAuth server config for later refresh."""
        async with _persist_lock:
            tokens = await self._load_tokens()
            data = token.model_dump()
            data["_oauth_config"] = {
                "token_endpoint": oauth_config.token_endpoint,
                "client_id": oauth_config.client_id,
                "client_secret": oauth_config.client_secret,
            }
            tokens[server_name] = data
            await self._save_tokens(tokens)
        _retry_not_before.pop(server_name, None)
        logger.info("Saved MCP OAuth token+config for '%s'", server_name)

    async def bind_server_origin(self, server_name: str, server_origin: str) -> None:
        """Record the origin of a token stored without one; the token is otherwise untouched.

        Done under the persist lock on the stored entry, so a token that a refresh replaced in the meantime keeps
        its new value, and a token that has an origin or is gone stays as it is.
        """
        async with _persist_lock:
            tokens = await self._load_tokens()
            entry = tokens.get(server_name)
            if not isinstance(entry, dict) or entry.get("server_origin"):
                return
            entry["server_origin"] = server_origin
            await self._save_tokens(tokens)
        logger.info("Bound the MCP OAuth token of '%s' to %s", server_name, server_origin)

    async def get_oauth_config(self, server_name: str) -> MCPOAuthConfig | None:
        """Retrieve stored OAuth config for a server (for token refresh)."""
        tokens = await self._load_tokens()
        entry = tokens.get(server_name)
        if not isinstance(entry, dict):
            return None
        cfg_data = entry.get("_oauth_config")
        if not isinstance(cfg_data, dict) or not cfg_data.get("token_endpoint"):
            return None
        return MCPOAuthConfig(
            authorization_endpoint="",
            token_endpoint=cfg_data["token_endpoint"],
            client_id=cfg_data["client_id"],
            client_secret=cfg_data.get("client_secret"),
        )

    async def delete_token(self, server_name: str) -> None:
        async with _persist_lock:
            tokens = await self._load_tokens()
            if server_name in tokens:
                del tokens[server_name]
                await self._save_tokens(tokens)
                logger.info("Deleted MCP OAuth token for '%s'", server_name)
        _retry_not_before.pop(server_name, None)

    async def refresh_token_exchange(
        self, server_name: str, oauth_config: MCPOAuthConfig, refresh_token: str
    ) -> MCPOAuthToken | MCPOAuthRefreshFailure:
        """Exchange refresh token with stampede protection.

        A caller that arrives while another exchange of the same server is running waits for it and takes what
        it stored. After a transient failure the token endpoint is not asked again for
        ``TRANSIENT_REFRESH_COOLDOWN_S``, whoever calls, so an outage is hit once per window and not once per call.
        The stored token is never deleted here: that is the provider's decision.
        """
        lock = _refresh_locks.setdefault(server_name, asyncio.Lock())
        async with lock:
            existing = await self.get_token(server_name)
            if existing is None:
                return MCPOAuthRefreshFailure("terminal", "the server was disconnected")
            if not existing.is_expired:
                return existing
            if time.monotonic() < _retry_not_before.get(server_name, 0.0):
                return MCPOAuthRefreshFailure("transient", "the token endpoint failed moments ago")

            outcome = await self._request_new_token(server_name, oauth_config, refresh_token, existing.server_origin)
            if isinstance(outcome, MCPOAuthRefreshFailure) and outcome.kind == "transient":
                _retry_not_before[server_name] = time.monotonic() + TRANSIENT_REFRESH_COOLDOWN_S
            else:
                _retry_not_before.pop(server_name, None)
            return outcome

    async def _request_new_token(
        self, server_name: str, oauth_config: MCPOAuthConfig, refresh_token: str, server_origin: str | None
    ) -> MCPOAuthToken | MCPOAuthRefreshFailure:
        """One refresh-token grant against the token endpoint, persisted when it succeeds.

        The new token belongs to the server the old one was granted for, so it keeps *server_origin*.
        """
        data = {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": oauth_config.client_id,
        }
        if oauth_config.client_secret:
            data["client_secret"] = oauth_config.client_secret

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(oauth_config.token_endpoint, data=data)
            body = _json_or_none(resp)
            if resp.status_code != 200:
                kind = classify_refresh_failure(resp.status_code, body)
                log = logger.error if kind == "terminal" else logger.warning
                log("MCP OAuth refresh failed for '%s': %d %s", server_name, resp.status_code, resp.text[:200])
                return MCPOAuthRefreshFailure(kind, f"HTTP {resp.status_code}")
            if not isinstance(body, dict) or not body.get("access_token"):
                logger.warning("MCP OAuth refresh for '%s' returned no access token", server_name)
                return MCPOAuthRefreshFailure("transient", "the grant carries no access token")

            new_token = MCPOAuthToken(
                access_token=body["access_token"],
                token_type=body.get("token_type", "Bearer"),
                refresh_token=body.get("refresh_token") or refresh_token,
                expires_at=time.time() + int(body.get("expires_in") or 3600),
                scope=body.get("scope"),
                server_origin=server_origin,
            )
            await self.save_token(server_name, new_token)
            if await self.get_token(server_name) is None:
                logger.info("MCP OAuth token refresh dropped for '%s': server was disconnected", server_name)
                return MCPOAuthRefreshFailure("terminal", "the server was disconnected")
            logger.info("MCP OAuth token refreshed for '%s'", server_name)
            return new_token
        except Exception as exc:
            logger.error("MCP OAuth refresh request failed for '%s'", server_name, exc_info=True)
            return MCPOAuthRefreshFailure("transient", type(exc).__name__)

    async def list_connected_servers(self) -> list[str]:
        """Return names of all MCP servers with stored OAuth tokens."""
        tokens = await self._load_tokens()
        return list(tokens.keys())

    async def get_all_statuses(self) -> dict[str, dict[str, object]]:
        """Return OAuth status for all servers: {name: {connected, reauth_required, scope}}.

        ``reauth_required`` here only covers what the stored token itself shows: a token past its expiry
        with no refresh token can never be renewed without the user. An expired token that has a refresh
        token is not a problem (it is renewed on use), and whether a server refuses the credentials it
        is given is the connection pool's knowledge, merged in by the API.
        """
        tokens = await self._load_tokens()
        result: dict[str, dict[str, object]] = {}
        for name, data in tokens.items():
            if not isinstance(data, dict):
                continue
            try:
                token = _parse_token(data)
            except ValueError:
                result[name] = {"connected": False, "reauth_required": True, "scope": None}
                continue
            result[name] = {
                "connected": True,
                "reauth_required": token.is_expired and not token.refresh_token,
                "scope": token.scope,
            }
        return result


_store_instance: DatabaseMCPOAuthTokenStore | None = None


def get_mcp_oauth_token_store() -> DatabaseMCPOAuthTokenStore:
    """Singleton accessor."""
    global _store_instance
    if _store_instance is None:
        _store_instance = DatabaseMCPOAuthTokenStore()
    return _store_instance
