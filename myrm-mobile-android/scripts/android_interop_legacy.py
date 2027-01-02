#!/usr/bin/env python3
"""Protocol and legacy fixture routes for the Android loopback E2EE test server."""

from typing import Any, Callable

from android_interop_support import PROTOCOL_VERSION, b64url_decode, b64url_encode


def register_legacy_routes(
    app: Any,
    state: dict[str, object],
    secret_key: bytes,
    get_e2ee_session_store: Callable[[], Any],
    crypto_error: type[Exception],
) -> None:
    from fastapi import Request
    from fastapi.responses import JSONResponse
    from starlette.responses import Response

    def token_of(request: Request) -> str | None:
        token = getattr(request.state, "e2ee_pair_token", None)
        return token if isinstance(token, str) and token.strip() else None

    def success(data: object) -> JSONResponse:
        return JSONResponse({"success": True, "data": data})

    def upgrade_required() -> JSONResponse:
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

    @app.post("/api/v1/remote-access/e2ee/handshake")
    async def handshake(request: Request) -> Response:
        body = await request.json()
        if state["force_426"]:
            state["force_426"] = False
            return upgrade_required()
        if body.get("type") != "e2ee_hello":
            return JSONResponse(status_code=400, content={"detail": "Expected e2ee_hello"})
        if body.get("version") != PROTOCOL_VERSION or not body.get("msg"):
            return upgrade_required()
        try:
            _, reply = await get_e2ee_session_store().create_from_hello(
                hello=b64url_decode(str(body["msg"])),
                static_secret=secret_key,
            )
        except crypto_error:
            return JSONResponse(status_code=400, content={"detail": "E2EE handshake failed"})
        return JSONResponse(
            {
                "success": True,
                "data": {"type": "e2ee_ready", "version": PROTOCOL_VERSION, "msg": b64url_encode(reply)},
            }
        )

    @app.post("/api/v1/echo")
    async def echo(request: Request) -> Response:
        token = token_of(request)
        if not token:
            from fastapi import HTTPException

            raise HTTPException(401, "Valid pairing token or WebUI session required")
        body = await request.json()
        return success({"received": body, "pairToken": token})

    @app.get("/api/v1/chats/{name}/echo")
    async def chat_echo(name: str, request: Request) -> Response:
        return success({"name": name, "pairToken": token_of(request)})

    @app.post("/api/v1/conflict")
    async def conflict(request: Request) -> Response:
        _ = token_of(request)
        return JSONResponse(status_code=409, content={"detail": "version conflict"})

    @app.post("/api/v1/redirect-post")
    async def redirect_post() -> Response:
        return Response(status_code=307, headers={"Location": "/api/v1/echo"})
