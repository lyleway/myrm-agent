#!/usr/bin/env python3
"""Loopback Android interop server: real E2EE middleware plus strict token-purpose fixtures.

[INPUT]
- --port, --server-root, --data-dir, optional --strict

[OUTPUT]
- Prints ``READY <desktop public key b64url>`` then serves real E2EE middleware routes for Android JVM tests.

[POS]
Test-only harness under myrm-mobile-android/scripts. Legacy endpoints mirror the shared core interop server;
--strict additionally enforces hub-list/control token purposes and exposes control endpoints for token lifecycle,
spawn, cron, external approvals and attach error-state tests.
"""

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

from android_interop_control import register_control_routes
from android_interop_legacy import register_legacy_routes
from android_interop_phase2 import register_phase2_routes, scenario_events
from android_interop_support import (
    CronSlashAliasMiddleware,
    decode_token,
    initial_state,
    install_lightweight_package_roots,
    mint_token,
)


def build_app(server_root: Path, strict: bool):
    install_lightweight_package_roots(server_root)
    from fastapi import FastAPI, HTTPException, Request
    from fastapi.responses import JSONResponse, StreamingResponse
    from starlette.responses import Response

    from app.middleware.e2ee import E2EEMiddleware
    from app.remote_access.e2ee import E2EECryptoError, generate_keypair, get_e2ee_session_store

    public_key, secret_key = generate_keypair()
    public_key_b64 = mint_public_key(public_key)
    state = initial_state()
    app = FastAPI()

    def success(data: object) -> JSONResponse:
        return JSONResponse({"success": True, "data": data})

    def token_of(request: Request) -> str | None:
        token = getattr(request.state, "e2ee_pair_token", None)
        return token if isinstance(token, str) and token.strip() else None

    def require(request: Request, purpose: str | None = None, chat_id: str | None = None) -> dict[str, object] | None:
        claims = decode_token(token_of(request))
        if not strict:
            return claims
        if claims is None:
            raise HTTPException(401, "Valid pairing token required")
        exp = claims.get("exp")
        if isinstance(exp, int) and exp < int(time.time()):
            raise HTTPException(401, "Invalid or expired pairing token")
        if purpose is not None and claims.get("purpose") != purpose:
            raise HTTPException(401, "Pair token not authorized for this path")
        if purpose == "mobile_hub" and chat_id is not None and claims.get("chat_id") != chat_id:
            raise HTTPException(401, "Pair token not authorized for this chat")
        return claims

    def chats() -> dict[str, dict[str, object]]:
        value = state["chats"]
        assert isinstance(value, dict)
        return value

    register_legacy_routes(app, state, secret_key, get_e2ee_session_store, E2EECryptoError)

    register_control_routes(app, state, get_e2ee_session_store)
    register_phase2_routes(app, state, require, success)

    @app.get("/api/v1/remote-access/mobile/sessions")
    async def mobile_sessions(request: Request) -> Response:
        require(request, "mobile_hub_list")
        token = token_of(request)
        if not token:
            raise HTTPException(401, "Valid pairing token or WebUI session required")
        active = [
            {"chatId": "chat-live", "agentId": "agent-1", "agentType": "general", "agentName": "General", "elapsedSeconds": 12}
        ]
        if strict:
            for chat_id, chat in chats().items():
                if chat_id != "chat-live" and (chat.get("running") or chat.get("awaiting_approval")):
                    active.append(
                        {"chatId": chat_id, "agentId": "agent-1", "agentType": "general", "agentName": "General", "elapsedSeconds": 1}
                    )
        return JSONResponse(
            {
                "success": True,
                "data": {
                    "activeSessions": active,
                    "recentSessions": [
                        {
                            "chatId": "chat-done",
                            "title": "Finished task",
                            "agentId": "agent-1",
                            "agentName": "General",
                            "updatedAt": "2027-01-01T00:00:00+00:00",
                        }
                    ],
                    "maxConcurrent": 3,
                    "availableSlots": 2,
                    "curtain": {"available": False, "active": False},
                    "echoPairToken": token,
                },
            }
        )

    @app.post("/api/v1/remote-access/pairing-token")
    async def issue_pairing_token(request: Request) -> Response:
        body = await request.json()
        purpose = str(body.get("purpose") or "mobile_hub_list")
        chat_id = body.get("chat_id")
        if strict:
            caller = require(request)
            assert caller is not None
            if caller.get("purpose") != "mobile_hub_list":
                raise HTTPException(403, "Only a hub-list token may mint a control token")
            if purpose != "mobile_hub" or not chat_id:
                raise HTTPException(400, "chat_id required to open a session")
        token = mint_token(purpose=purpose, chat_id=chat_id if purpose == "mobile_hub" else None)
        return success({"token": token, "mobilePath": "/mobile", "mobileUrl": None})

    @app.post("/api/v1/remote-access/pairing-token/refresh")
    async def refresh_pairing_token(request: Request) -> Response:
        claims = decode_token(token_of(request))
        if claims is None:
            raise HTTPException(401, "Invalid or expired pairing token")
        exp = claims.get("exp")
        if strict and (claims.get("purpose") == "mobile_ws" or not isinstance(exp, int) or exp + 300 < int(time.time())):
            raise HTTPException(401, "Invalid or expired pairing token")
        purpose = str(claims.get("purpose") or "mobile_hub_list")
        chat_id = claims.get("chat_id")
        token = mint_token(purpose=purpose, chat_id=chat_id if isinstance(chat_id, str) else None)
        return success({"token": token, "mobilePath": "/mobile", "mobileUrl": None})

    @app.get("/api/v1/remote-access/mobile/spawn-options")
    async def spawn_options(request: Request) -> Response:
        require(request, "mobile_hub_list")
        return success(
            {
                "agents": [{"id": "agent-1", "name": "General", "avatar": None}],
                "projects": [{"id": "proj-1", "name": "Demo", "color": "#123456"}],
                "defaultAgentId": "agent-1",
            }
        )

    @app.post("/api/v1/remote-access/mobile/spawn")
    async def spawn(request: Request) -> Response:
        require(request, "mobile_hub_list")
        body = await request.json()
        agent_id = str(body.get("agent_id") or "")
        message = str(body.get("initial_message") or "")
        if not agent_id or not message:
            raise HTTPException(422, "agent_id and initial_message are required")
        counter = int(state["spawn_counter"]) + 1
        state["spawn_counter"] = counter
        chat_id = f"chat-spawn-{counter}"
        chats()[chat_id] = {"running": False, "awaiting_approval": False, "attach": "stream"}
        token = mint_token("mobile_hub", chat_id)
        return success({"chatId": chat_id, "token": token, "mobilePath": "/mobile", "mobileUrl": None})

    @app.get("/api/v1/agents/chat/{chat_id}/turn-state")
    async def turn_state(chat_id: str, request: Request) -> Response:
        require(request, "mobile_hub", chat_id)
        if not strict:
            return success({"running": True, "awaitingApproval": False})
        chat = chats().get(chat_id) or {}
        return success({"running": bool(chat.get("running")), "awaitingApproval": bool(chat.get("awaiting_approval"))})

    @app.get("/api/v1/agents/chat/{chat_id}/attach")
    async def attach(chat_id: str, request: Request) -> Response:
        require(request, "mobile_hub", chat_id)
        if not strict:
            async def legacy_events():
                yield 'data: {"type":"text","data":"hello"}\n\n'
                await asyncio.sleep(0.25)
                yield 'data: {"type":"text","data":"你好"}\n\n'
                yield ": ping\n\n"

            return StreamingResponse(legacy_events(), media_type="text/event-stream")
        chat = chats().get(chat_id)
        if not chat:
            raise HTTPException(404, "No active task found for this chat in memory")
        mode = str(chat.get("attach", "stream"))
        if mode == "404":
            raise HTTPException(404, "No active task found for this chat in memory")
        if mode in ("401", "403"):
            raise HTTPException(int(mode), "Attach refused")
        if mode == "slow_headers":
            state["slow_header_requests"] = int(state["slow_header_requests"]) + 1
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if await request.is_disconnected():
                    state["slow_header_disconnects"] = int(state["slow_header_disconnects"]) + 1
                    return JSONResponse(status_code=499, content={"detail": "client disconnected"})
                await asyncio.sleep(0.05)
        if mode in ("snapshot", "cancel"):
            return StreamingResponse(scenario_events(mode), media_type="text/event-stream")
        if mode == "long":
            async def long_events():
                state["active_long_streams"] = int(state["active_long_streams"]) + 1
                try:
                    yield 'data: {"type":"text","data":"first"}\n\n'
                    for index in range(1, 30):
                        await asyncio.sleep(0.1)
                        yield f'data: {{"type":"text","data":"late-{index}"}}\n\n'
                finally:
                    state["active_long_streams"] = max(0, int(state["active_long_streams"]) - 1)
                    state["closed_long_streams"] = int(state["closed_long_streams"]) + 1

            return StreamingResponse(long_events(), media_type="text/event-stream")

        async def events():
            yield 'data: {"type":"text","data":"hello"}\n\n'

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.post("/api/v1/agents/agent-stream")
    async def agent_stream(request: Request) -> Response:
        body = await request.json()
        chat_id = body.get("chat_id")
        if not isinstance(chat_id, str) or not chat_id:
            raise HTTPException(422, "chat_id required")
        require(request, "mobile_hub", chat_id)
        state["last_agent_stream_body"] = body
        mode = str(state["agent_stream_mode"])
        if mode == "409":
            raise HTTPException(409, "This approval has already been resolved.")
        if strict:
            chat = chats().setdefault(chat_id, {"running": False, "awaiting_approval": False, "attach": "stream"})
            chat["running"] = False
            chat["awaiting_approval"] = False

        async def events():
            if mode == "slow":
                yield 'data: {"type":"text","data":"opened"}\n\n'
                await asyncio.sleep(0.4)
            elif mode == "midstream_error":
                yield 'data: {"type":"text","data":"partial"}\n\n'
                await asyncio.sleep(0.1)
                raise RuntimeError("midstream drop")
            yield 'data: {"type":"message_end","data":""}\n\n'

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.post("/api/v1/agents/chats/{chat_id}/steer")
    async def steer(chat_id: str, request: Request) -> Response:
        require(request, "mobile_hub", chat_id)
        body = await request.json()
        message = str(body.get("message") or "")
        if not message.strip():
            return JSONResponse({"success": False, "message": "Steering message cannot be empty", "code": 400})
        steered = state["steered"]
        assert isinstance(steered, list)
        steered.append({"chat_id": chat_id, "message": message})
        chat = chats().get(chat_id)
        if chat and chat.get("running") and not chat.get("steer_reject"):
            return success({"steered": True, "chat_id": chat_id})
        return JSONResponse({"success": False, "message": "No active agent for this chat", "code": 404})

    @app.post("/api/v1/agents/chats/{chat_id}/cancel")
    async def cancel(chat_id: str, request: Request) -> Response:
        require(request, "mobile_hub", chat_id)
        cancelled = state["cancelled"]
        assert isinstance(cancelled, list)
        cancelled.append(chat_id)
        mode = str(state["cancel_mode"])
        if mode == "500":
            raise HTTPException(500, "cancel failed")
        if mode == "slow":
            await asyncio.sleep(1.0)
        chat = chats().get(chat_id)
        if chat and (chat.get("running") or chat.get("awaiting_approval")):
            chat["running"] = False
            chat["awaiting_approval"] = False
            return success({"cancelled": True, "chat_id": chat_id})
        return JSONResponse({"success": False, "message": "No active agent for this chat", "code": 404})

    @app.get("/api/v1/chats/{chat_id}/approvals")
    async def list_chat_approvals(chat_id: str, request: Request) -> Response:
        require(request, "mobile_hub", chat_id)
        return JSONResponse({"approvals": state["approvals"], "desktop_only": state["desktop_only"]})

    @app.post("/api/v1/chats/{chat_id}/approvals/{approval_id}/resolve")
    async def resolve_chat_approval(chat_id: str, approval_id: str, request: Request) -> Response:
        require(request, "mobile_hub", chat_id)
        body = await request.json()
        if set(body.keys()) != {"decision"} or body.get("decision") not in ("approve", "deny", "reject"):
            raise HTTPException(422, "Invalid phone decision")
        approvals = state["approvals"]
        assert isinstance(approvals, list)
        for index, record in enumerate(approvals):
            if record.get("id") == approval_id and record.get("chat_id") == chat_id:
                removed = approvals.pop(index)
                decisions = state["approval_decisions"]
                assert isinstance(decisions, list)
                decisions.append({"chat_id": chat_id, "id": approval_id, "decision": body["decision"]})
                return JSONResponse(removed)
        raise HTTPException(404, "Approval not found")

    @app.get("/api/v1/cron/")
    async def cron_list(request: Request) -> Response:
        status = state["cron_status"]
        if status in (401, 403):
            raise HTTPException(int(status), "Cron not authorized")
        return JSONResponse(
            {
                "items": [
                    {
                        "id": "job-1",
                        "name": "Daily report",
                        "status": "active",
                        "job_type": "cron",
                        "schedule": {"kind": "cron", "expr": "0 8 * * *", "tz": "Asia/Shanghai"},
                        "next_run_at": "2027-01-03T00:00:00Z",
                        "last_status": "success",
                        "last_error": None,
                    }
                ],
                "total": 1,
                "offset": 0,
                "limit": 20,
                "has_more": False,
            }
        )

    @app.post("/api/v1/cron/{job_id}/trigger")
    async def cron_trigger(job_id: str, request: Request) -> Response:
        status = state["cron_status"]
        if status in (401, 403):
            raise HTTPException(int(status), "Cron not authorized")
        return JSONResponse({"triggered": True}, status_code=202)

    app.add_middleware(E2EEMiddleware)
    app.add_middleware(CronSlashAliasMiddleware)
    return app, public_key_b64


def mint_public_key(public_key: bytes) -> str:
    from android_interop_support import b64url_encode

    return b64url_encode(public_key)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--server-root", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    args.data_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("MYRM_DATA_DIR", str(args.data_dir))
    os.environ.setdefault("DEPLOY_MODE", "local")
    sys.path.insert(0, str(args.server_root))
    app, public_key_b64 = build_app(args.server_root, args.strict)
    print(f"READY {public_key_b64}", flush=True)
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
