"""Browser Recording API — WebSocket + REST endpoints.


[INPUT]
- app.services.browser_recording.session_manager (POS: session lifecycle management)
- app.services.browser_recording.skill_generator (POS: skill generation from sessions)
- app.services.agent.gateway (POS: access to active BrowserSession via AgentGateway)
- app.core.infra.ws_origin_guard (POS: WebSocket origin verification)

[OUTPUT]
- router: FastAPI APIRouter with recording endpoints

[POS]
HTTP/WebSocket entry layer for Browser Skill Recording Wizard.
WebSocket `/ws/recording` for real-time control, REST for session queries and skill generation.
On `start`, bridges ActionCaptureEngine (Harness) to the active BrowserSession's Page,
forwarding captured steps to the frontend via WebSocket in real-time.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import TYPE_CHECKING

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from app.api.browser_recording.schemas import (
    GenerateSkillRequest,
    GenerateSkillResponse,
    RecordingSessionResponse,
    RecordingStepResponse,
)
from app.core.infra.ws_origin_guard import verify_ws_origin
from app.services.browser_recording.session_manager import (
    get_session,
    get_session_export,
    list_active_sessions,
    register_session,
    remove_session,
    step_to_dict,
)
from app.services.browser_recording.skill_generator import (
    generate_skill_from_session,
)

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.browser.action_capture import ActionStep
    from patchright.async_api import Page

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/recording/sessions")
async def list_sessions() -> list[dict[str, object]]:
    """List active recording sessions."""
    return list_active_sessions()


@router.get("/recording/sessions/{session_id}", response_model=RecordingSessionResponse)
async def get_session_detail(session_id: str) -> RecordingSessionResponse:
    """Get recording session details with all steps."""
    export = get_session_export(session_id, include_screenshots=False)
    if not export:
        raise HTTPException(status_code=404, detail=f"Session not found: {session_id}")

    raw_steps = export.get("steps")
    steps = [RecordingStepResponse.model_validate(s) for s in raw_steps] if isinstance(raw_steps, list) else []
    return RecordingSessionResponse(
        session_id=str(export["session_id"]),
        status=str(export["status"]),
        start_url=str(export.get("start_url", "")),
        step_count=len(steps),
        steps=steps,
    )


@router.post("/recording/generate-skill", response_model=GenerateSkillResponse)
async def generate_skill(req: GenerateSkillRequest) -> GenerateSkillResponse:
    """Generate a Browser Skill from a completed recording session.

    Generating a skill writes to the local skill store (~/.myrm/skills),
    which the agent cannot load when local skills are disabled
    (MYRM_ALLOW_LOCAL_SKILLS=0) — fail closed there.
    """
    from app.api.skills._deploy_capability import require_local_skills_capability

    require_local_skills_capability()

    session = get_session(req.session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"Session not found: {req.session_id}")

    if session.status != "stopped":
        raise HTTPException(
            status_code=400,
            detail=f"Session must be stopped before generating skill. Current status: {session.status}",
        )

    if not session.steps:
        raise HTTPException(status_code=400, detail="No recorded steps in session")

    description = req.description
    if not description:
        from app.services.agent.llm_access import get_optional_llm_for_user
        from app.services.browser_recording.skill_generator import (
            default_skill_description,
            generate_skill_description,
        )

        generated = await generate_skill_description(await get_optional_llm_for_user(), session)
        description = generated or default_skill_description(session)

    _, content, credential_placeholders = generate_skill_from_session(
        session=session,
        skill_name=req.skill_name,
        description=description,
    )

    from app.core.skills.creation.service import SkillCreationService

    skill_svc = SkillCreationService()
    save_result = await skill_svc.save_skill(
        name=req.skill_name,
        content=content,
        description=description,
    )
    if not save_result.success:
        logger.error(
            "Failed to save skill from recording %s: %s",
            req.session_id,
            save_result.error,
        )
        raise HTTPException(status_code=500, detail=save_result.error or "Failed to save skill")

    # The recording session is no longer needed once the skill is saved;
    # drop it eagerly instead of waiting for the 30-minute TTL prune.
    remove_session(req.session_id)

    # The skill system keys skills by name and computes the canonical id on
    # save; surface that real id (falling back to the name) instead of the
    # throwaway recording id so the response matches stored skill metadata.
    return GenerateSkillResponse(
        skill_id=save_result.skill_id or req.skill_name,
        skill_name=req.skill_name,
        description=description,
        step_count=len(session.steps),
        credential_placeholders=credential_placeholders,
        skill_content=content,
    )


class _WsStepForwarder:
    """Bridges ActionCaptureEngine callbacks to a WebSocket client."""

    def __init__(self, ws: WebSocket) -> None:
        self._ws = ws

    async def on_step(self, step: ActionStep) -> None:
        try:
            await self._ws.send_text(json.dumps({"type": "step", **step_to_dict(step)}))
        except Exception:
            pass


def _get_active_page() -> Page | None:
    """Retrieve the Playwright Page from the active Agent's BrowserSession."""
    from myrm_agent_harness.toolkits.browser.session import BrowserSession

    from app.services.agent.gateway import get_agent_gateway

    session = get_agent_gateway().get_first_active_browser_session()
    if not isinstance(session, BrowserSession):
        return None
    try:
        return session.get_active_page()
    except Exception:
        return None


async def _send_error(ws: WebSocket, message: str) -> None:
    await ws.send_text(json.dumps({"type": "error", "message": message}))


@router.websocket("/ws/recording")
async def recording_websocket(ws: WebSocket) -> None:
    """WebSocket endpoint for real-time recording control.

    Client messages:
        {"type": "start", "url": "..."} — start recording (binds to Agent's active Page); answered by an error
            while a recording runs, or when the page does not answer within the start budget (the connection stays open)
        {"type": "stop"} — stop recording
        {"type": "pause"} — pause recording
        {"type": "resume"} — resume recording
        {"type": "step", ...} — manually inject a step (fallback when no Page)
        {"type": "delete_step", "seq": N} — delete a step
        {"type": "ping"} — keepalive

    Server messages:
        {"type": "session_started", "session_id": "...", "mode": "auto"|"manual"}
        {"type": "step", ...} — new step captured
        {"type": "session_stopped", "session_id": "...", "step_count": N}
        {"type": "error", "message": "..."}
        {"type": "pong"}
    """
    if not await verify_ws_origin(ws):
        return
    await ws.accept()
    logger.info("Recording WebSocket client connected")

    from myrm_agent_harness.toolkits.browser.action_capture import (
        ActionCaptureEngine,
        ActionStep,
        ActionType,
        CaptureAttachTimeoutError,
        CaptureSession,
    )

    capture_engine: ActionCaptureEngine | None = None
    forwarder: _WsStepForwarder | None = None
    current_session: CaptureSession | None = None

    try:
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await _send_error(ws, "Invalid JSON")
                continue

            msg_type = msg.get("type", "")

            if msg_type == "ping":
                await ws.send_text(json.dumps({"type": "pong"}))

            elif msg_type == "start":
                page = _get_active_page()
                mode = "auto" if page is not None else "manual"

                if page is not None:
                    if capture_engine is not None:
                        await _send_error(ws, "A recording is already in progress; stop it first")
                        continue
                    capture_engine = ActionCaptureEngine(page, capture_screenshots=True)
                    forwarder = _WsStepForwarder(ws)
                    capture_engine.add_callback(forwarder)
                    try:
                        current_session = await capture_engine.start(start_url=msg.get("url", ""))
                    except CaptureAttachTimeoutError as error:
                        # Nothing was started on the page: the connection goes on as it was before the start.
                        capture_engine = forwarder = None
                        await _send_error(ws, str(error))
                        continue
                else:
                    session_id = uuid.uuid4().hex[:12]
                    current_session = CaptureSession(
                        session_id=session_id,
                        start_url=msg.get("url", ""),
                        start_time=time.time(),
                    )

                register_session(current_session)
                await ws.send_text(
                    json.dumps(
                        {
                            "type": "session_started",
                            "session_id": current_session.session_id,
                            "mode": mode,
                        }
                    )
                )
                if mode == "manual":
                    logger.info("Recording started in manual mode (no active browser page)")

            elif msg_type == "stop":
                if capture_engine:
                    await capture_engine.stop()
                    capture_engine = None
                if current_session:
                    current_session.status = "stopped"
                    await ws.send_text(
                        json.dumps(
                            {
                                "type": "session_stopped",
                                "session_id": current_session.session_id,
                                "step_count": len(current_session.steps),
                            }
                        )
                    )
                    current_session = None

            elif msg_type == "pause":
                if capture_engine:
                    await capture_engine.pause()
                elif current_session and current_session.status == "recording":
                    current_session.status = "paused"
                await ws.send_text(json.dumps({"type": "paused"}))

            elif msg_type == "resume":
                if capture_engine:
                    await capture_engine.resume()
                elif current_session and current_session.status == "paused":
                    current_session.status = "recording"
                await ws.send_text(json.dumps({"type": "resumed"}))

            elif msg_type == "step":
                if not current_session or current_session.status != "recording":
                    await _send_error(ws, "No active recording session")
                    continue

                try:
                    action_type = ActionType(msg.get("action", "click"))
                except ValueError:
                    await _send_error(ws, f"Unknown action type: {msg.get('action')}")
                    continue

                step = ActionStep(
                    seq=current_session.next_seq,
                    action=action_type,
                    selector=msg.get("selector", ""),
                    value=msg.get("value", ""),
                    url=msg.get("url", ""),
                    title=msg.get("title", ""),
                    element_text=msg.get("element_text", ""),
                    element_role=msg.get("element_role", ""),
                    is_password=msg.get("is_password", False),
                    modifiers=msg.get("modifiers", []),
                    label=msg.get("label", ""),
                    screenshot_b64=msg.get("screenshot_b64"),
                )
                current_session.add_step(step)
                await ws.send_text(
                    json.dumps(
                        {
                            "type": "step",
                            **step_to_dict(step),
                        }
                    )
                )

            elif msg_type == "delete_step":
                if not current_session:
                    continue
                seq = msg.get("seq")
                if seq is not None:
                    current_session.steps = [s for s in current_session.steps if s.seq != seq]
                    await ws.send_text(
                        json.dumps(
                            {
                                "type": "step_deleted",
                                "seq": seq,
                            }
                        )
                    )

    except WebSocketDisconnect:
        logger.info("Recording WebSocket client disconnected")
    except Exception as exc:
        logger.error(f"Recording WebSocket error: {exc}")
    finally:
        if capture_engine:
            try:
                await capture_engine.stop()
            except Exception:
                pass
            if forwarder:
                capture_engine.remove_callback(forwarder)
        if current_session:
            if current_session.status in ("recording", "paused"):
                current_session.status = "stopped"
