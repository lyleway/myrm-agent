"""Access guard for the Mem0-compatible API.

[INPUT]
- app.core.security.auth.identity::is_loopback_ip (POS: loopback client classification)
- app.api.openai_compat.auth::verify_api_key (POS: strict API key verification for compatibility APIs)

[OUTPUT]
- require_local_or_api_key: FastAPI dependency allowing loopback requests and requiring a valid API key elsewhere.

[POS]
Mem0 routes carry no per-endpoint credential check; the backend's identity middleware alone lets a LAN client on a
host without an admin password resolve to the local user. This dependency keeps the local Mem0 SDK workflow on
loopback while ensuring any non-loopback caller presents a real API key, matching the /v1 compatibility surface.
"""

from __future__ import annotations

from fastapi import Header, Request

from app.api.openai_compat.auth import verify_api_key
from app.core.security.auth.identity import is_loopback_ip


async def require_local_or_api_key(
    request: Request,
    authorization: str | None = Header(None),
) -> None:
    client_ip = request.client.host if request.client else ""
    if is_loopback_ip(client_ip):
        return
    await verify_api_key(authorization)


__all__ = ["require_local_or_api_key"]
