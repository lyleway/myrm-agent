#!/usr/bin/env python3
"""Loopback FastAPI server for Rust <-> Python E2EE interop tests.

[INPUT]
- --port, --server-root (myrm-agent-server checkout), --data-dir (isolated state directory)

[OUTPUT]
- Prints ``READY <desktop public key b64url>`` then serves the real ``E2EEMiddleware``, real ``E2EESessionStore``
  and real Noise/frame primitives from ``app/remote_access/e2ee`` on 127.0.0.1

[POS]
Test-only harness. It skips the heavy package re-export barrels (``app.middleware.__init__`` and
``app.remote_access.__init__``) so only FastAPI, uvicorn, pydantic-settings, cryptography and PyNaCl are needed, while
the actual middleware, session store, key format and wire responses are the production ones.
"""

import argparse
import asyncio
import os
import sys
import types
from pathlib import Path

PROTOCOL_VERSION = 2


def install_lightweight_package_roots(server_root: Path) -> None:
    """Expose real submodules without executing unrelated package __init__ barrels."""
    for name, relative in (
        ("app", "app"),
        ("app.middleware", "app/middleware"),
        ("app.remote_access", "app/remote_access"),
        ("app.config", "app/config"),
    ):
        package = types.ModuleType(name)
        package.__path__ = [str(server_root / relative)]
        sys.modules[name] = package


def build_app(server_root: Path):
    install_lightweight_package_roots(server_root)
    from multipart_fallback import install_if_missing

    install_if_missing()
    from fastapi import FastAPI, Form, Request, UploadFile
    from fastapi.responses import JSONResponse, StreamingResponse
    from starlette.responses import Response

    from app.middleware.e2ee import E2EEMiddleware
    from app.remote_access.e2ee import (
        E2EE_CONTENT_TYPE,
        E2EECryptoError,
        b64url_decode,
        b64url_encode,
        generate_keypair,
        get_e2ee_session_store,
    )

    public_key, secret_key = generate_keypair()
    public_key_b64 = b64url_encode(public_key)
    state = {"force_426": False}
    app = FastAPI()

    @app.get("/healthz")
    async def healthz() -> dict[str, object]:
        return {"ok": True}

    @app.post("/__test/forget_sessions")
    async def forget_sessions() -> dict[str, object]:
        store = get_e2ee_session_store()
        async with store._lock:  # noqa: SLF001 - test control endpoint
            store._sessions.clear()  # noqa: SLF001
        return {"ok": True}

    @app.post("/__test/arm_426")
    async def arm_426() -> dict[str, object]:
        state["force_426"] = True
        return {"ok": True}

    @app.post("/api/v1/remote-access/e2ee/handshake")
    async def handshake(request: Request) -> Response:
        body = await request.json()
        if state["force_426"]:
            state["force_426"] = False
            return _upgrade_required()
        if body.get("type") != "e2ee_hello":
            return JSONResponse(status_code=400, content={"detail": "Expected e2ee_hello"})
        if body.get("version") != PROTOCOL_VERSION or not body.get("msg"):
            return _upgrade_required()
        try:
            _, reply = await get_e2ee_session_store().create_from_hello(
                hello=b64url_decode(str(body["msg"])),
                static_secret=secret_key,
            )
        except E2EECryptoError:
            return JSONResponse(status_code=400, content={"detail": "E2EE handshake failed"})
        return JSONResponse(
            {
                "success": True,
                "data": {
                    "type": "e2ee_ready",
                    "version": PROTOCOL_VERSION,
                    "msg": b64url_encode(reply),
                },
            }
        )

    def _upgrade_required() -> JSONResponse:
        return JSONResponse(
            status_code=426,
            content={
                "detail": {
                    "code": "e2ee_upgrade_required",
                    "message": "E2EE protocol version 2 is required",
                    "supported": [PROTOCOL_VERSION],
                }
            },
            headers={"Upgrade": f"myrm-e2ee/{PROTOCOL_VERSION}"},
        )

    @app.get("/api/v1/remote-access/mobile/sessions")
    async def mobile_sessions(request: Request) -> Response:
        token = getattr(request.state, "e2ee_pair_token", None)
        if not token:
            return JSONResponse(status_code=401, content={"detail": "Valid pairing token or WebUI session required"})
        return JSONResponse(
            {
                "success": True,
                "data": {
                    "activeSessions": [
                        {
                            "chatId": "chat-live",
                            "agentId": "agent-1",
                            "agentType": "general",
                            "agentName": "General",
                            "elapsedSeconds": 12,
                        }
                    ],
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

    @app.post("/api/v1/echo")
    async def echo(request: Request) -> Response:
        token = getattr(request.state, "e2ee_pair_token", None)
        if not token:
            return JSONResponse(status_code=401, content={"detail": "Valid pairing token or WebUI session required"})
        body = await request.json()
        return JSONResponse({"success": True, "data": {"received": body, "pairToken": token}})

    @app.get("/api/v1/chats/{name}/echo")
    async def chat_echo(name: str, request: Request) -> Response:
        token = getattr(request.state, "e2ee_pair_token", None)
        return JSONResponse({"success": True, "data": {"name": name, "pairToken": token}})

    @app.post("/api/v1/conflict")
    async def conflict(request: Request) -> Response:
        _ = getattr(request.state, "e2ee_pair_token", None)
        return JSONResponse(status_code=409, content={"detail": "version conflict"})

    @app.post("/api/v1/redirect-post")
    async def redirect_post() -> Response:
        return Response(status_code=307, headers={"Location": "/api/v1/echo"})

    @app.get("/api/v1/agents/chat/c1/turn-state")
    async def turn_state() -> Response:
        return JSONResponse({"success": True, "data": {"running": True, "awaitingApproval": False}})

    @app.post("/api/v1/remote-access/pairing-token/ws-ticket")
    async def voice_ticket(request: Request) -> Response:
        token = getattr(request.state, "e2ee_pair_token", None)
        if not token:
            return JSONResponse(status_code=401, content={"detail": "Valid pairing token required"})
        return JSONResponse({"success": True, "data": {"ticket": "voice-ticket-test"}})

    @app.post("/api/v1/remote-access/mobile/push/register")
    async def mobile_push_register(request: Request) -> Response:
        token = getattr(request.state, "e2ee_pair_token", None)
        if not token:
            return JSONResponse(status_code=401, content={"detail": "Valid pairing token required"})
        body = await request.json()
        return JSONResponse(
            {
                "success": True,
                "data": {
                    "hostId": body.get("hostId") or "0" * 32,
                    "deviceId": body.get("deviceId"),
                    "transport": body.get("transport"),
                    "registered": True,
                    "seenHostId": body.get("hostId"),
                },
            }
        )

    @app.post("/api/v1/remote-access/mobile/push/unregister")
    async def mobile_push_unregister(request: Request) -> Response:
        token = getattr(request.state, "e2ee_pair_token", None)
        if not token:
            return JSONResponse(status_code=401, content={"detail": "Valid pairing token required"})
        body = await request.json()
        return JSONResponse(
            {
                "success": True,
                "data": {
                    "hostId": body.get("hostId") or "0" * 32,
                    "deviceId": body.get("deviceId"),
                    "transport": body.get("transport"),
                    "removed": True,
                    "seenHostId": body.get("hostId"),
                },
            }
        )

    @app.post("/proxy/me/api/v1/files/upload")
    async def cloud_upload_files(
        request: Request,
        files: list[UploadFile] = Form(...),
        chat_id: str | None = Form(default=None),
    ) -> Response:
        if request.headers.get("authorization") != "Bearer cloud-test-token":
            return JSONResponse(status_code=401, content={"detail": "Bearer cloud-test-token required"})
        uploaded = []
        for upload in files:
            content = await upload.read()
            uploaded.append(
                {
                    "file_name": upload.filename,
                    "content_type": upload.content_type,
                    "size": len(content),
                    "content": content.decode("utf-8", "replace"),
                }
            )
        return JSONResponse(
            {
                "success": True,
                "data": {
                    "uploaded_count": len(uploaded),
                    "chat_id": chat_id,
                    "files": uploaded,
                },
            }
        )

    @app.get("/api/v1/agents/chat/c1/attach")
    async def attach() -> StreamingResponse:
        async def events():
            yield 'data: {"type":"text","data":"hello"}\n\n'
            await asyncio.sleep(0.25)
            yield 'data: {"type":"text","data":"你好"}\n\n'
            yield ": ping\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    assert E2EE_CONTENT_TYPE == "application/e2ee+json"
    app.add_middleware(E2EEMiddleware)
    return app, public_key_b64


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--server-root", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    args.data_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("MYRM_DATA_DIR", str(args.data_dir))
    os.environ.setdefault("DEPLOY_MODE", "local")
    sys.path.insert(0, str(args.server_root))
    app, public_key_b64 = build_app(args.server_root)
    print(f"READY {public_key_b64}", flush=True)
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
