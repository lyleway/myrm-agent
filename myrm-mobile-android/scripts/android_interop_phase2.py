#!/usr/bin/env python3
"""Phase 2A routes and controls for the Android loopback E2EE interop server: chat history, takeaway, relay landing."""

import asyncio
from typing import Any, Callable


def register_phase2_routes(
    app: Any,
    state: dict[str, object],
    require: Callable[..., dict[str, object] | None],
    success: Callable[[object], Any],
) -> None:
    from fastapi import HTTPException, Request
    from fastapi.responses import JSONResponse
    from starlette.responses import Response

    def chat_details() -> dict[str, dict[str, object]]:
        value = state["chat_details"]
        assert isinstance(value, dict)
        return value

    def chat_messages() -> dict[str, list[dict[str, object]]]:
        value = state["chat_messages"]
        assert isinstance(value, dict)
        return value

    @app.get("/api/v1/chats/{chat_id}")
    async def chat_detail(chat_id: str, request: Request) -> Response:
        require(request, "mobile_hub", chat_id)
        detail = chat_details().get(chat_id, {})
        return success(
            {
                "chat": {
                    "id": chat_id,
                    "title": str(detail.get("title") or "Fixture chat"),
                    "actionMode": str(detail.get("action_mode") or "agent"),
                    "agent_id": str(detail.get("agent_id") or "agent-1"),
                }
            }
        )

    @app.get("/api/v1/chats/{chat_id}/messages")
    async def chat_message_page(chat_id: str, request: Request, before: str | None = None, limit: int = 50) -> Response:
        require(request, "mobile_hub", chat_id)
        messages = list(chat_messages().get(chat_id, []))
        if before:
            index = next((i for i, item in enumerate(messages) if item.get("messageId") == before), None)
            candidates = messages[:index] if index is not None else messages
        else:
            candidates = messages
        page = candidates[-max(1, min(limit, 100)) :]
        has_more = len(candidates) > len(page)
        next_cursor = str(page[0]["messageId"]) if page and has_more else None
        return success(
            {
                "messages": page,
                "has_more": has_more,
                "next_cursor": next_cursor,
            }
        )

    @app.get("/api/v1/remote-access/mobile/takeover/{chat_id}/snapshot")
    async def takeover_snapshot(chat_id: str, request: Request) -> Response:
        require(request, "mobile_hub", chat_id)
        mode = str(state.get("takeover_mode") or "404")
        if mode == "404":
            raise HTTPException(404, "No active browser session for this chat")
        payload: dict[str, object] = {
            "screenshot_base64": "aGVsbG8=",
            "mime_type": "image/png",
            "refs": {"e1": {"role": "button", "name": "Continue"}},
            "page_url": "https://example.com/takeover",
            "page_title": "Takeover preview",
            "viewport_width": 1280,
            "viewport_height": 720,
        }
        override = state.get("takeover_payload")
        if isinstance(override, dict):
            payload.update(override)
        return success(payload)

    @app.get("/d/{device}/{rest:path}")
    async def relay_landing(device: str, rest: str) -> Response:
        mode = str(state.get("relay_landing_mode") or "ok")
        if mode == "200":
            return JSONResponse({"ok": True}, status_code=200)
        location = "/" + rest.lstrip("/") if rest else "/mobile"
        cookie_device = "zyxwvutsrqponmlkjihgfe" if mode == "wrong_device" else device
        headers = {"Location": location}
        if mode != "missing_cookie":
            headers["Set-Cookie"] = (
                f"myrm_device={cookie_device}; Path=/; HttpOnly; SameSite=Lax; Secure"
            )
        return Response(status_code=302, headers=headers)

    @app.post("/__test/set_chat_fixture")
    async def control_set_chat_fixture(request: Request) -> dict[str, object]:
        body = await request.json()
        chat_id = str(body.get("chat_id") or "")
        detail: dict[str, object] = {}
        if "action_mode" in body:
            detail["action_mode"] = body["action_mode"]
        if "agent_id" in body:
            detail["agent_id"] = body["agent_id"]
        if "title" in body:
            detail["title"] = body["title"]
        if detail:
            chat_details()[chat_id] = detail
        if "messages" in body:
            chat_messages()[chat_id] = list(body.get("messages") or [])
        return {"ok": True}

    @app.post("/__test/set_takeover")
    async def control_set_takeover(request: Request) -> dict[str, object]:
        body = await request.json()
        state["takeover_mode"] = str(body.get("mode") or "404")
        state["takeover_payload"] = body.get("payload")
        return {"ok": True}

    @app.post("/__test/set_relay_landing")
    async def control_set_relay_landing(request: Request) -> dict[str, object]:
        body = await request.json()
        state["relay_landing_mode"] = str(body.get("mode") or "ok")
        return {"ok": True}


async def scenario_events(mode: str):
    """SSE fixtures for chat history/catchup/termination scenarios."""
    if mode == "snapshot":
        yield (
            'data: {"type":"catchup_snapshot","messageId":"m-live","data":'
            '{"content":"Partial answer","progress_steps":['
            '{"step_key":"call-1","tool_name":"bash","status":"running","items":[{"text":"running bash"}]}]}}\n\n'
        )
        await asyncio.sleep(0.02)
        yield 'data: {"type":"message","data":" continued","messageId":"m-live"}\n\n'
        await asyncio.sleep(0.02)
        yield 'data: {"type":"tool_start","tool_name":"bash","tool_call_id":"call-1","messageId":"m-live"}\n\n'
        yield 'data: {"type":"tool_end","tool_name":"bash","tool_call_id":"call-1","messageId":"m-live"}\n\n'
        yield 'data: {"type":"message_end","messageId":"m-live"}\n\n'
        return
    if mode == "cancel":
        yield 'data: {"type":"message","data":"partial before cancel","messageId":"m-cancel"}\n\n'
        await asyncio.sleep(0.02)
        yield 'data: {"type":"tool_start","tool_name":"bash","tool_call_id":"call-2","messageId":"m-cancel"}\n\n'
        yield 'data: {"type":"agent_cancelled","messageId":"m-cancel","data":{"reason":"user_cancelled"}}\n\n'
        return
    yield 'data: {"type":"text","data":"hello"}\n\n'
