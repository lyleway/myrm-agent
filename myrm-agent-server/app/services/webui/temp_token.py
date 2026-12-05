"""
[INPUT]
- app.config.settings::settings.webui (POS: token TTL and rate limits)
- app.services.webui.pending_setup_store (POS: disk-backed pending token with its credential generation)
- app.services.webui.admin_store (POS: admin credential persistence)
- app.services.webui.session (POS: signed session cookies)

[OUTPUT]
- TempTokenService.generate_token / consume_token / validate_token
- temp_token_service singleton

[POS]
WebUI setup 短期令牌（内存 + 磁盘，支持 WEBUI_SETUP_TOKEN 注入）。令牌只在签发时的凭据代际内有效：管理员创建前为空代际，之后为会话签名密钥指纹；进入新代际（创建管理员、其后每次密钥轮换）即让旧令牌失效。
"""

from __future__ import annotations

import logging
import os
import secrets
import time

from app.config.settings import settings
from app.services.webui.admin_store import admin_is_configured
from app.services.webui.pending_setup_store import (
    SetupToken,
    clear_pending_setup_token,
    load_pending_setup_token,
    save_pending_setup_token,
)
from app.services.webui.session import session_key_fingerprint

logger = logging.getLogger(__name__)


def _current_generation() -> str | None:
    """Credential state a setup token belongs to: None until the first admin exists, then the signing key id.

    A setup token can create the first admin or be exchanged for an admin session, so it must not
    outlive the credentials guarding those sessions; rotating the signing key (password change,
    protection enabled) ends the generation.
    """
    return session_key_fingerprint() if admin_is_configured() else None


class TempTokenService:
    """Setup token store with hourly rate limiting and disk persistence."""

    def __init__(self) -> None:
        self._entries: dict[str, SetupToken] = {}
        self._issued_timestamps: list[float] = []
        self._bootstrap_from_disk()
        self._bootstrap_from_env()

    def _register(self, entry: SetupToken, *, persist: bool) -> None:
        self._entries[entry.token] = entry
        if persist:
            save_pending_setup_token(entry)

    def _bootstrap_from_disk(self) -> None:
        pending = load_pending_setup_token()
        if pending is not None:
            self._register(pending, persist=False)

    def _bootstrap_from_env(self) -> None:
        env_token = os.getenv("WEBUI_SETUP_TOKEN", "").strip()
        if not env_token:
            return
        if admin_is_configured():
            # The variable bootstraps the first admin; once one exists it would be a password-free way in.
            logger.info("WEBUI_SETUP_TOKEN ignored: an admin account already exists")
            return
        expiry = float(settings.webui.token_expiry)
        expires_at = time.time() + expiry
        self._register(SetupToken(token=env_token, expires_at=expires_at, generation=None), persist=True)
        logger.info("WebUI setup token loaded from WEBUI_SETUP_TOKEN")

    def _prune_stale(self) -> None:
        """Drop tokens that expired or were issued under an earlier credential generation."""
        now = time.time()
        generation = _current_generation()
        stale = [key for key, entry in self._entries.items() if entry.expires_at <= now or entry.generation != generation]
        for key in stale:
            del self._entries[key]
        if stale:
            clear_pending_setup_token()
        self._issued_timestamps = [ts for ts in self._issued_timestamps if now - ts < 3600]

    def _can_issue(self) -> bool:
        self._prune_stale()
        return len(self._issued_timestamps) < settings.webui.token_max_per_hour

    def generate_token(self) -> str:
        if not self._can_issue():
            raise RuntimeError("WebUI temp token hourly limit exceeded")
        token = secrets.token_urlsafe(32)
        expires_at = time.time() + float(settings.webui.token_expiry)
        self._register(SetupToken(token=token, expires_at=expires_at, generation=_current_generation()), persist=True)
        self._issued_timestamps.append(time.time())
        return token

    def consume_token(self, token: str) -> bool:
        self._prune_stale()
        entry = self._entries.get(token)
        if entry is None or entry.expires_at <= time.time():
            return False
        del self._entries[token]
        clear_pending_setup_token()
        return True

    def validate_token(self, token: str) -> bool:
        self._prune_stale()
        entry = self._entries.get(token)
        return entry is not None and entry.expires_at > time.time()


temp_token_service = TempTokenService()


__all__ = ["TempTokenService", "temp_token_service"]
