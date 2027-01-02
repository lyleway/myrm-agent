#!/usr/bin/env python3
"""Shared helpers for the Android loopback E2EE test server."""

import base64
import json
import secrets
import sys
import time
import types
from pathlib import Path

PROTOCOL_VERSION = 2


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def b64url_decode(text: str) -> bytes:
    padded = text + "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def mint_token(
    purpose: str = "mobile_hub_list",
    chat_id: str | None = None,
    ttl_seconds: int = 3600,
    jti: str | None = None,
) -> str:
    now = int(time.time())
    body = {
        "chat_id": chat_id,
        "purpose": purpose,
        "exp": now + ttl_seconds,
        "iat": now,
        "jti": jti or secrets.token_hex(4),
    }
    return b64url_encode(json.dumps(body, separators=(",", ":")).encode("utf-8")) + ".sig"


def decode_token(token: str | None) -> dict[str, object] | None:
    if not token or "." not in token:
        return None
    try:
        body_b64, _ = token.rsplit(".", 1)
        value = json.loads(b64url_decode(body_b64))
        return value if isinstance(value, dict) else None
    except Exception:
        return None


class CronSlashAliasMiddleware:
    """Rewrites /api/v1/cron to /api/v1/cron/ before E2EE computes the frame AAD."""

    def __init__(self, app: object) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, object], receive: object, send: object) -> None:
        if scope.get("type") == "http" and scope.get("path") == "/api/v1/cron":
            scope = dict(scope)
            scope["path"] = "/api/v1/cron/"
        await self.app(scope, receive, send)  # type: ignore[operator]


def install_lightweight_package_roots(server_root: Path) -> None:
    for name, relative in (
        ("app", "app"),
        ("app.middleware", "app/middleware"),
        ("app.remote_access", "app/remote_access"),
        ("app.config", "app/config"),
    ):
        package = types.ModuleType(name)
        package.__path__ = [str(server_root / relative)]
        sys.modules[name] = package


def initial_state() -> dict[str, object]:
    return {
        "force_426": False,
        "chats": {},
        "approvals": [],
        "desktop_only": 0,
        "approval_decisions": [],
        "cancelled": [],
        "steered": [],
        "cron_status": None,
        "spawn_counter": 0,
        "agent_stream_mode": "fast",
        "last_agent_stream_body": None,
        "active_long_streams": 0,
        "closed_long_streams": 0,
        "slow_header_requests": 0,
        "slow_header_disconnects": 0,
        "cancel_mode": "fast",
        "chat_details": {},
        "chat_messages": {},
        "takeover_mode": "404",
        "takeover_payload": None,
        "relay_landing_mode": "ok",
    }
