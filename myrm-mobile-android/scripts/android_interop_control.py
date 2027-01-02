#!/usr/bin/env python3
"""Control endpoints for the Android loopback E2EE test server."""

from typing import Any, Callable


def register_control_routes(app: Any, state: dict[str, object], get_e2ee_session_store: Callable[[], Any]) -> None:
    from fastapi import Request

    from android_interop_support import mint_token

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

    @app.post("/__test/mint_token")
    async def control_mint_token(request: Request) -> dict[str, object]:
        body = await request.json()
        token = mint_token(
            purpose=str(body.get("purpose") or "mobile_hub_list"),
            chat_id=body.get("chat_id"),
            ttl_seconds=int(body.get("ttl_seconds", 3600)),
        )
        return {"token": token}

    @app.post("/__test/set_chat_state")
    async def control_set_chat_state(request: Request) -> dict[str, object]:
        body = await request.json()
        chat_id = str(body.get("chat_id") or "")
        chats = state["chats"]
        assert isinstance(chats, dict)
        if body.get("remove"):
            chats.pop(chat_id, None)
        else:
            chats[chat_id] = {
                "running": bool(body.get("running", False)),
                "awaiting_approval": bool(body.get("awaiting_approval", False)),
                "attach": str(body.get("attach", "stream")),
                "steer_reject": bool(body.get("steer_reject", False)),
            }
        return {"ok": True}

    @app.post("/__test/set_approvals")
    async def control_set_approvals(request: Request) -> dict[str, object]:
        body = await request.json()
        state["approvals"] = list(body.get("approvals", []))
        state["desktop_only"] = int(body.get("desktop_only", 0))
        return {"ok": True}

    @app.post("/__test/set_cron_status")
    async def control_set_cron_status(request: Request) -> dict[str, object]:
        body = await request.json()
        state["cron_status"] = body.get("status")
        return {"ok": True}

    @app.post("/__test/set_agent_stream")
    async def control_set_agent_stream(request: Request) -> dict[str, object]:
        body = await request.json()
        state["agent_stream_mode"] = str(body.get("mode") or "fast")
        return {"ok": True}

    @app.post("/__test/set_cancel")
    async def control_set_cancel(request: Request) -> dict[str, object]:
        body = await request.json()
        state["cancel_mode"] = str(body.get("mode") or "fast")
        return {"ok": True}

    @app.get("/__test/stream_stats")
    async def control_stream_stats() -> dict[str, object]:
        return {
            "active": int(state["active_long_streams"]),
            "closed": int(state["closed_long_streams"]),
            "slow_header_requests": int(state["slow_header_requests"]),
            "slow_header_disconnects": int(state["slow_header_disconnects"]),
        }

    @app.get("/__test/recorded")
    async def control_recorded() -> dict[str, object]:
        return {
            "approval_decisions": state["approval_decisions"],
            "cancelled": state["cancelled"],
            "steered": state["steered"],
            "last_agent_stream_body": state["last_agent_stream_body"],
        }
