"""Relay settings routes: the owner's address and token for their self-hosted relay.

[INPUT]
- app.remote_access.relay (POS: the relay manager, its status and config errors)
- app.remote_access.trust_zone (POS: trust zones)

[OUTPUT]
- router: ``GET|PUT|DELETE /remote-access/relay``, mounted by ``router.py``

[POS]
These settings decide where this desktop's phone traffic goes, so only the desktop's owner may read or change them: a
request from a local-trusted zone, or one carrying a WebUI session. A paired phone (pair token) is neither, and the
relay connector refuses this path for relayed requests as well. The token is accepted and never returned. A managed
sandbox has no relay: its ingress belongs to the platform.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.api.remote_access.schemas import RelayConfigureRequest
from app.config.deploy_mode import is_sandbox
from app.core.utils.response_utils import success_response
from app.remote_access.relay import RelayConfigError, RelayStatus, get_relay_manager
from app.remote_access.trust_zone import TrustZone

router = APIRouter()


def _require_owner(request: Request) -> None:
    if is_sandbox():
        raise HTTPException(status_code=403, detail="The relay is not available in managed deployments")
    local = getattr(request.state, "trust_zone", None) == TrustZone.LOCAL_TRUSTED.value
    if not local and not getattr(request.state, "session_username", None):
        raise HTTPException(status_code=403, detail="Only the desktop owner can use the relay settings")


def _payload(status: RelayStatus) -> JSONResponse:
    return success_response(
        data={
            "state": status.state.value,
            "configured": status.configured,
            "baseUrl": status.base_url,
            "deviceId": status.device_id,
            "linkBase": status.link_base,
            "error": status.error,
        }
    )


@router.get("")
async def relay_status(request: Request) -> JSONResponse:
    _require_owner(request)
    return _payload(get_relay_manager().status())


@router.put("")
async def relay_configure(body: RelayConfigureRequest, request: Request) -> JSONResponse:
    _require_owner(request)
    try:
        status = await get_relay_manager().configure(base_url=body.base_url, token=body.token, enabled=body.enabled)
    except RelayConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _payload(status)


@router.delete("")
async def relay_clear(request: Request) -> JSONResponse:
    _require_owner(request)
    return _payload(await get_relay_manager().clear())


__all__ = ["router"]
