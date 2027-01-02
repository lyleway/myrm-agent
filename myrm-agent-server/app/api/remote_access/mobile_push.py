"""Native mobile push device registration routes.

[INPUT]
- app.remote_access.mobile_gate::require_remote_access_gate (POS: pair token or session admission for hub endpoints)
- app.core.web_push.native_push (POS: host identity and host/device-scoped device token registry)
- app.middleware.revocation_guard::credential_class_of (POS: credential class that revocation cascades through)
- app.api.remote_access.schemas::MobilePushRegisterRequest, MobilePushUnregisterRequest

[OUTPUT]
- router: POST /mobile/push/register and POST /mobile/push/unregister
- registration responses echo host/device identifiers but never the raw device token

[POS]
Paired-device native push token lifecycle over the sealed mobile channel. Registrations are scoped to this host and the
calling device, filed under the admitting credential class, and removed when that class is revoked.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.api.remote_access.schemas import MobilePushRegisterRequest, MobilePushUnregisterRequest
from app.core.security.auth.connection_registry import CredentialClass
from app.core.utils.response_utils import success_response
from app.core.web_push.native_push import (
    current_host_id,
    get_mobile_push_device_service,
)
from app.middleware.revocation_guard import credential_class_of
from app.remote_access.mobile_gate import require_remote_access_gate

router = APIRouter()


def _credential_class(request: Request) -> CredentialClass | None:
    scope = getattr(request, "scope", None)
    state = scope.get("state") if isinstance(scope, dict) else None
    return credential_class_of(state if isinstance(state, dict) else {})


def _require_current_host(requested_host_id: str | None, current_host_id_value: str) -> None:
    if requested_host_id is not None and requested_host_id != current_host_id_value:
        raise HTTPException(status_code=409, detail="Push device is registered for another host")


@router.post("/mobile/push/register")
async def register_mobile_push_device(body: MobilePushRegisterRequest, request: Request) -> JSONResponse:
    """Register or update this device's APNs/FCM token for this host."""
    require_remote_access_gate(request)
    host_id = current_host_id()
    _require_current_host(body.host_id, host_id)
    record = await get_mobile_push_device_service().register_device(
        host_id=host_id,
        device_id=body.device_id,
        transport=body.transport,
        token=body.token,
        credential_class=_credential_class(request),
    )
    return success_response(
        data={
            "hostId": record.host_id,
            "deviceId": record.device_id,
            "transport": record.transport.value,
            "registered": True,
        }
    )


@router.post("/mobile/push/unregister")
async def unregister_mobile_push_device(body: MobilePushUnregisterRequest, request: Request) -> JSONResponse:
    """Remove this device's native push token registration from this host."""
    require_remote_access_gate(request)
    host_id = current_host_id()
    _require_current_host(body.host_id, host_id)
    removed = await get_mobile_push_device_service().unregister_device(
        host_id=host_id,
        device_id=body.device_id,
        transport=body.transport,
    )
    return success_response(
        data={
            "hostId": host_id,
            "deviceId": body.device_id,
            "transport": body.transport,
            "removed": removed > 0,
        }
    )


__all__ = ["router"]
