"""Remote access HTTP routes: tunnel control, pairing tokens, mobile hub, node events.

[POS]
REST API for `/api/v1/remote-access/*` (tunnel, pairing, mobile sessions with read-only pendingTaskApprovals hint, node event ingestion).
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.api.remote_access.mobile_push import router as mobile_push_router
from app.api.remote_access.relay import router as relay_router
from app.api.remote_access.schemas import (
    PAIRING_PURPOSES,
    E2EEHelloRequest,
    MobileSpawnRequest,
    NodeEventRequest,
    PairingTokenRequest,
    TunnelStartRequest,
)
from app.core.security.client_address import client_ip
from app.core.utils.response_utils import success_response
from app.remote_access.e2ee import (
    E2EE_PROTOCOL_VERSION,
    E2EECryptoError,
    admit_handshake,
    b64url_decode,
    b64url_encode,
    get_e2ee_session_store,
    load_or_create_daemon_keypair,
)
from app.remote_access.mobile_gate import (
    require_mobile_pair_chat_access,
    require_remote_access_gate,
    resolve_request_pair_token,
)
from app.remote_access.pairing import (
    BROWSER_TAKEOVER_PURPOSE,
    MOBILE_HUB_CONTROL_PURPOSE,
    MOBILE_HUB_LIST_PURPOSE,
    MOBILE_WS_PURPOSE,
    create_pairing_token,
    parse_pairing_token,
    refresh_pairing_token,
)
from app.remote_access.pairing_links import (
    mobile_path_for_pairing_token,
    mobile_url_for_path,
)
from app.remote_access.tunnel_manager import get_tunnel_manager
from app.server.runtime_dev_info import get_runtime_dev_info
from app.services.agent.gateway import get_agent_gateway

logger = logging.getLogger(__name__)

router = APIRouter()
router.include_router(relay_router, prefix="/relay")
router.include_router(mobile_push_router)


@router.post("/e2ee/handshake")
async def e2ee_handshake(body: E2EEHelloRequest, request: Request) -> JSONResponse:
    """Answer the browser's first Noise message; the session id comes back inside the encrypted reply."""
    retry_after = admit_handshake(client_ip(request))
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail=f"Too many handshakes. Try again in {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )
    if body.type != "e2ee_hello":
        raise HTTPException(status_code=400, detail="Expected e2ee_hello")
    if body.version != E2EE_PROTOCOL_VERSION or not body.msg:
        # A browser still running a page from before this protocol reloads and handshakes again.
        raise HTTPException(
            status_code=426,
            detail={
                "code": "e2ee_upgrade_required",
                "message": f"E2EE protocol version {E2EE_PROTOCOL_VERSION} is required",
                "supported": [E2EE_PROTOCOL_VERSION],
            },
            headers={"Upgrade": f"myrm-e2ee/{E2EE_PROTOCOL_VERSION}"},
        )
    keypair = load_or_create_daemon_keypair()
    try:
        _, reply = await get_e2ee_session_store().create_from_hello(
            hello=b64url_decode(body.msg), static_secret=keypair.secret_key
        )
    except E2EECryptoError as exc:
        raise HTTPException(status_code=400, detail="E2EE handshake failed") from exc
    return success_response(
        data={"type": "e2ee_ready", "version": E2EE_PROTOCOL_VERSION, "msg": b64url_encode(reply)},
    )


@router.get("/tunnel/status")
async def tunnel_status() -> JSONResponse:
    status = get_tunnel_manager().status()
    return success_response(
        data={
            "state": status.state.value,
            "publicUrl": status.public_url,
            "error": status.error,
            "provider": status.provider,
        }
    )


@router.get("/tailscale/status")
async def tailscale_status() -> JSONResponse:
    from app.remote_access.tailscale_service import probe_tailscale_status

    info = await probe_tailscale_status()
    return success_response(
        data={
            "installed": info.installed,
            "running": info.running,
            "ips": list(info.ips),
            "fqdn": info.fqdn,
            "nodeName": info.node_name,
            "tailnet": info.tailnet,
            "user": info.user,
            "serveUrl": info.serve_url,
        }
    )


@router.post("/tunnel/start")
async def tunnel_start(body: TunnelStartRequest) -> JSONResponse:
    port = body.local_port or get_runtime_dev_info()["backend_port"]
    status = await get_tunnel_manager().start(local_port=port)
    if status.state.value == "error":
        raise HTTPException(status_code=503, detail=status.error or "Tunnel start failed")
    return success_response(
        data={
            "state": status.state.value,
            "publicUrl": status.public_url,
            "error": status.error,
            "provider": status.provider,
        }
    )


@router.post("/tunnel/stop")
async def tunnel_stop() -> JSONResponse:
    status = await get_tunnel_manager().stop()
    return success_response(
        data={
            "state": status.state.value,
            "publicUrl": status.public_url,
            "error": status.error,
            "provider": status.provider,
        }
    )


@router.post("/pairing-token", response_model=None)
async def issue_pairing_token(body: PairingTokenRequest, request: Request) -> JSONResponse:
    if body.purpose not in PAIRING_PURPOSES:
        raise HTTPException(status_code=400, detail="Unsupported pairing token purpose")

    # Judge the caller by the token the gate admitted: resolved the same way, so the sealed header of an E2EE session counts.
    caller = parse_pairing_token(resolve_request_pair_token(request))
    if caller and caller.get("purpose") == MOBILE_HUB_LIST_PURPOSE:
        if not body.chat_id:
            raise HTTPException(status_code=400, detail="chat_id required to open a session")
        from app.services.chat.chat_service import ChatService

        # Running and finished hub cards alike may mint control tokens; only
        # chat existence matters (trashed chats are excluded by the repo).
        if await ChatService.get_chat_metadata(body.chat_id) is None:
            raise HTTPException(status_code=404, detail="Chat not found")
        token = create_pairing_token(chat_id=body.chat_id, purpose=MOBILE_HUB_CONTROL_PURPOSE)
        mobile_path = mobile_path_for_pairing_token(
            token=token,
            purpose=MOBILE_HUB_CONTROL_PURPOSE,
            chat_id=body.chat_id,
        )
        mobile_url = await mobile_url_for_path(mobile_path)
        return success_response(
            data={"token": token, "mobilePath": mobile_path, "mobileUrl": mobile_url},
        )

    if caller and caller.get("purpose") == MOBILE_HUB_CONTROL_PURPOSE:
        # A control token acts on one chat: the takeover link of that chat is the only token it may mint.
        if body.purpose != BROWSER_TAKEOVER_PURPOSE or body.chat_id != caller.get("chat_id"):
            raise HTTPException(status_code=403, detail="A control token may only mint the takeover token of its own chat")

    if body.purpose == MOBILE_HUB_LIST_PURPOSE and body.chat_id:
        raise HTTPException(status_code=400, detail="mobile_hub_list tokens must not bind chat_id")
    if body.purpose == MOBILE_HUB_CONTROL_PURPOSE and not body.chat_id:
        raise HTTPException(status_code=400, detail="mobile_hub control tokens require chat_id")
    if body.purpose == BROWSER_TAKEOVER_PURPOSE and not body.chat_id:
        raise HTTPException(status_code=400, detail="browser_takeover tokens require chat_id")
    token = create_pairing_token(chat_id=body.chat_id, purpose=body.purpose)
    mobile_path = mobile_path_for_pairing_token(
        token=token,
        purpose=body.purpose,
        chat_id=body.chat_id,
    )
    mobile_url = await mobile_url_for_path(mobile_path)
    return success_response(
        data={"token": token, "mobilePath": mobile_path, "mobileUrl": mobile_url},
    )


@router.post("/pairing-token/refresh", response_model=None)
async def refresh_pairing_token_route(request: Request) -> JSONResponse:
    # Renew the token the gate admitted: resolved the same way, so the sealed header of an E2EE session counts.
    refreshed = refresh_pairing_token(resolve_request_pair_token(request))
    if refreshed is None:
        raise HTTPException(status_code=401, detail="Invalid or expired pairing token")
    body = parse_pairing_token(refreshed)
    chat_id = body.get("chat_id") if body else None
    purpose = body.get("purpose") if body else MOBILE_HUB_LIST_PURPOSE
    mobile_path = mobile_path_for_pairing_token(
        token=refreshed,
        purpose=purpose if isinstance(purpose, str) else MOBILE_HUB_LIST_PURPOSE,
        chat_id=chat_id if isinstance(chat_id, str) else None,
    )
    mobile_url = await mobile_url_for_path(mobile_path)
    return success_response(
        data={"token": refreshed, "mobilePath": mobile_path, "mobileUrl": mobile_url},
    )


@router.post("/pairing-token/ws-ticket", response_model=None)
async def issue_voice_ticket(request: Request) -> JSONResponse:
    """Trade a control token for a voice ticket: a WebSocket address cannot carry the sealed pair header."""
    caller = parse_pairing_token(resolve_request_pair_token(request))
    if caller is None or caller["purpose"] != MOBILE_HUB_CONTROL_PURPOSE or caller["chat_id"] is None:
        raise HTTPException(status_code=403, detail="Only a control token can open a voice socket")
    ticket = create_pairing_token(chat_id=caller["chat_id"], purpose=MOBILE_WS_PURPOSE)
    return success_response(data={"ticket": ticket})


@router.get("/mobile/spawn-options")
async def mobile_spawn_options(request: Request) -> JSONResponse:
    """Return agent and project lists for mobile session spawn form."""
    require_remote_access_gate(request)

    from app.services.agent.agent_service import AgentService
    from app.services.project.project_service import ProjectService

    agents_raw, _ = await AgentService.get_agent_list(page=1, page_size=100)
    agents = [{"id": a.id, "name": a.display_name or a.id, "avatar": a.avatar} for a in agents_raw]
    projects = await ProjectService.list_projects()
    project_items = [{"id": p["id"], "name": p["name"], "color": p.get("color")} for p in projects]
    default_agent_id = agents[0]["id"] if agents else None

    return success_response(
        data={
            "agents": agents,
            "projects": project_items,
            "defaultAgentId": default_agent_id,
        },
    )


@router.post("/mobile/spawn")
async def mobile_spawn(body: MobileSpawnRequest, request: Request) -> JSONResponse:
    """Create a new chat session from Mobile Hub and return a scoped pair token."""
    require_remote_access_gate(request)

    import uuid

    from app.database.dto import ChatCreate
    from app.services.chat.chat_service import ChatService

    chat_id = str(uuid.uuid4())
    chat_data = ChatCreate(chat_id=chat_id, title=body.initial_message[:80], agent_id=body.agent_id)
    await ChatService.create_or_update_chat(chat_data)

    if body.project_id:
        from app.services.project.project_service import ProjectService

        project = await ProjectService.get_project(body.project_id)
        if project:
            await ProjectService.move_chat_to_project(chat_id, body.project_id)

    token = create_pairing_token(chat_id=chat_id, purpose=MOBILE_HUB_CONTROL_PURPOSE)
    mobile_path = mobile_path_for_pairing_token(
        token=token,
        purpose=MOBILE_HUB_CONTROL_PURPOSE,
        chat_id=chat_id,
    )
    mobile_url = await mobile_url_for_path(mobile_path)

    return success_response(
        data={
            "chatId": chat_id,
            "token": token,
            "mobilePath": mobile_path,
            "mobileUrl": mobile_url,
        },
    )


@router.get("/mobile/sessions")
async def mobile_sessions(request: Request) -> JSONResponse:
    require_remote_access_gate(request)

    from app.remote_access.mobile_hub_payload import (
        annotate_active_sessions,
        build_recent_sessions,
        count_pending_task_approvals,
        resolve_agent_display_names,
    )
    from app.services.locked_use.curtain_bridge import curtain_status_payload

    gateway = get_agent_gateway()
    agent_names = await resolve_agent_display_names()
    active_sessions, active_chat_ids = annotate_active_sessions(gateway, agent_names)
    recent_sessions = await build_recent_sessions(active_chat_ids, agent_names)
    return success_response(
        data={
            "activeSessions": active_sessions,
            "recentSessions": recent_sessions,
            "maxConcurrent": gateway.config.max_per_user,
            "availableSlots": gateway.get_available_slots(),
            "curtain": curtain_status_payload(),
            "pendingTaskApprovals": await count_pending_task_approvals(),
        },
    )


@router.get("/mobile/takeover/{chat_id}/snapshot")
async def mobile_takeover_snapshot(chat_id: str, request: Request) -> JSONResponse:
    """Return browser snapshot for mobile takeover live preview."""
    require_remote_access_gate(request)
    require_mobile_pair_chat_access(request, chat_id)
    from app.services.agent.browser_snapshot import (
        BrowserSnapshotUnavailableError,
        collect_browser_snapshot_payload,
    )

    try:
        payload = await collect_browser_snapshot_payload(session_id=chat_id)
    except BrowserSnapshotUnavailableError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return success_response(data=payload)


# ---------------------------------------------------------------------------
# Node event ingestion — external systems / mobile nodes trigger automation
# ---------------------------------------------------------------------------


@router.post("/node/events")
async def receive_node_event(body: NodeEventRequest, request: Request) -> JSONResponse:
    """Ingest a system event from a paired mobile node or external automation.

    Authenticated via a hub_list pair token sealed in an E2EE session, or a WebUI session.
    Dispatches the event to CronScheduler.dispatch_system_event which matches
    against active SystemEventTrigger rules.
    """
    require_remote_access_gate(request, strict_pair=False)

    from app.core.cron.adapters.setup import get_cron_scheduler

    scheduler = get_cron_scheduler()
    try:
        triggered = await scheduler.dispatch_system_event(
            source=body.source,
            event_type=body.event_type,
            payload=body.payload,
        )
    except Exception as exc:
        logger.warning("Node event dispatch failed: %s", exc)
        triggered = 0

    return success_response(data={"triggered": triggered})


__all__ = ["router"]
