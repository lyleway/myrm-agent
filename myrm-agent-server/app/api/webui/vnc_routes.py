"""VNC visual desktop API routes for local mode.

[INPUT]
- myrm_agent_harness.toolkits.vnc::VncServer (POS: VNC server lifecycle manager)
- myrm_agent_harness.toolkits.vnc::TakeoverCoordinator (POS: human-agent control handoff)
- myrm_agent_harness.utils.runtime.user_control::get_user_control (POS: process-wide "a person drives the agent's browser/desktop" fact)
- myrm_agent_harness.api::sanitize_event_data (POS: redaction every event payload passes before it is written)
- fastapi (POS: HTTP routing)

[OUTPUT]
- router: APIRouter with VNC status/start/stop/takeover (GET state, POST take/renew)/resume endpoints

[POS]
HTTP API layer exposing VNC server control and takeover coordination
for local (non-SaaS) deployments. SaaS mode uses CP API instead.
Takeover works without VNC (a local headed window or the desktop client is taken the same way): the
coordinator's state changes are reflected into the process-wide UserControl, which makes the Agent's
browser and desktop tools wait while a person drives. The client renews the lease by POSTing again.
Registers lifecycle hooks on TakeoverCoordinator to capture pre/post
page snapshots and persist TakeoverTrace events to EventLog. The takeover and hand-back responses wait for the
snapshots, so each waits at most `_TRACE_CAPTURE_TIMEOUT_MS`. The trace is written to the backend directly, past the
logger that redacts every other event, so its page state (URLs, accessibility tree) is redacted here.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

from fastapi import APIRouter, HTTPException
from myrm_agent_harness.api import sanitize_event_data
from pydantic import BaseModel

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.vnc import TakeoverCoordinator, TakeoverState, VncServer

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/vnc", tags=["vnc"])

_vnc_server: VncServer | None = None
_takeover_coordinator: TakeoverCoordinator | None = None
_pre_takeover_snapshot: str = ""
_pre_takeover_url: str = ""
_takeover_start_time: float = 0.0


class VncStatusResponse(BaseModel):
    available: bool
    status: str
    websocket_port: int = 6080
    password: str = ""
    display_num: int | None = None
    error: str | None = None


class TakeoverResponse(BaseModel):
    state: str
    started_at: float | None = None
    timeout_s: int = 300
    remaining_s: int | None = None
    learned: bool = False


class TakeoverRequest(BaseModel):
    reason: str = ""


def _get_vnc_server() -> VncServer | None:
    """Lazy-import and cache VncServer singleton."""
    global _vnc_server  # noqa: PLW0603
    if _vnc_server is None:
        try:
            from myrm_agent_harness.toolkits.vnc import VncServer as _Cls

            _vnc_server = _Cls()
        except ImportError:
            return None
    return _vnc_server


def _get_takeover() -> TakeoverCoordinator | None:
    """Lazy-import and cache TakeoverCoordinator singleton."""
    global _takeover_coordinator  # noqa: PLW0603
    if _takeover_coordinator is None:
        try:
            from myrm_agent_harness.toolkits.vnc import TakeoverCoordinator as _Cls

            _takeover_coordinator = _Cls(
                on_state_change=_reflect_in_user_control,
                on_takeover_start=_on_takeover_start,
                on_takeover_end=_on_takeover_end,
            )
        except ImportError:
            return None
    return _takeover_coordinator


def _reflect_in_user_control(state: TakeoverState) -> None:
    """Make the Agent's tools wait exactly while a person holds control."""
    from myrm_agent_harness.toolkits.vnc import TakeoverState as _State
    from myrm_agent_harness.utils.runtime.user_control import get_user_control

    control = get_user_control()
    if state == _State.USER_TAKEOVER:
        control.acquire()
    else:
        control.release()


# The trace is taken inside the user's takeover and hand-back responses, and it needs only the main frame's text: it
# waits for an iframe that does not answer this long, not as long as an Agent snapshot does.
_TRACE_CAPTURE_TIMEOUT_MS = 3_000


async def _capture_page_state() -> tuple[str, str]:
    """Capture current page ARIA tree and URL from active browser session.

    Returns (aria_tree, page_url). Empty strings if unavailable.
    """
    try:
        from app.services.agent.gateway import get_agent_gateway

        gateway = get_agent_gateway()
        session = gateway.get_first_active_browser_session()
        if session is None:
            return "", ""

        from myrm_agent_harness.toolkits.browser.session import BrowserSession

        if not isinstance(session, BrowserSession):
            return "", ""

        tab_ctrl = getattr(session, "_tab_controller", None)
        if tab_ctrl is None:
            return "", ""

        page = tab_ctrl.get_active_page()
        if page is None:
            return "", ""

        from myrm_agent_harness.toolkits.browser.snapshot import capture_page_snapshot

        capture = await capture_page_snapshot(
            page,
            scope="interactive",
            compact=True,
            include_iframes=False,
            max_tokens=1500,
            timeout_ms=_TRACE_CAPTURE_TIMEOUT_MS,
        )
        return capture.tree, page.url
    except Exception as e:
        logger.warning("Takeover trace skipped, page state not captured: %s", e.__cause__ or e)
        return "", ""


async def _on_takeover_start(reason: str) -> None:
    """Lifecycle hook: capture pre-takeover page state."""
    global _pre_takeover_snapshot, _pre_takeover_url, _takeover_start_time  # noqa: PLW0603
    _takeover_start_time = time.time()
    _pre_takeover_snapshot, _pre_takeover_url = await _capture_page_state()
    if _pre_takeover_snapshot:
        logger.info("Takeover trace: pre-snapshot captured")


# The accessibility tree is kept to this length; the redaction reads a little further, so a credential that straddles
# the cut is masked whole before the cut is made.
_ARIA_TREE_LIMIT = 3000
_ARIA_TREE_READ_AHEAD = 1000


def _redacted_trace(
    pre_url: str, post_url: str, pre_snapshot: str, post_snapshot: str, reason: str, duration_s: float
) -> dict[str, object]:
    """The takeover trace as it is written: the page state (URLs, accessibility trees) redacted and clipped."""
    read = _ARIA_TREE_LIMIT + _ARIA_TREE_READ_AHEAD
    trace = sanitize_event_data(
        {
            "pre_url": pre_url,
            "post_url": post_url,
            "pre_aria_tree": pre_snapshot[:read],
            "post_aria_tree": post_snapshot[:read],
            "reason": reason,
            "duration_s": duration_s,
        }
    )
    for key in ("pre_aria_tree", "post_aria_tree"):
        tree = trace.get(key)
        if isinstance(tree, str):
            trace[key] = tree[:_ARIA_TREE_LIMIT]
    return trace


async def _on_takeover_end(reason: str) -> None:
    """Lifecycle hook: capture post-takeover page state and write TakeoverTrace event."""
    global _pre_takeover_snapshot, _pre_takeover_url, _takeover_start_time  # noqa: PLW0603

    if not _pre_takeover_snapshot:
        return

    post_snapshot, post_url = await _capture_page_state()
    duration_s = round(time.time() - _takeover_start_time, 1)

    pre_snap = _pre_takeover_snapshot
    pre_url = _pre_takeover_url
    _pre_takeover_snapshot = ""
    _pre_takeover_url = ""
    _takeover_start_time = 0.0

    if not post_snapshot:
        return

    has_page_change = (pre_snap != post_snapshot) or (pre_url != post_url)
    if not has_page_change:
        logger.debug("Takeover trace: no page change detected, skipping event")
        return

    trace_data = _redacted_trace(pre_url, post_url, pre_snap, post_snapshot, reason, duration_s)

    try:
        from app.services.agent.gateway import get_agent_gateway

        gateway = get_agent_gateway()
        result = gateway.get_active_event_log_backend()
        if result is None:
            logger.debug("Takeover trace: no active agent with EventLogBackend")
            return

        session_id, backend = result

        from myrm_agent_harness.agent.event_log.types import EventPayload, StructuredEvent

        event = StructuredEvent(
            sequence=0,
            timestamp=time.time(),
            event_type="takeover_trace",
            session_id=session_id,
            data=EventPayload(**trace_data),
        )
        await backend.append([event])
        logger.info("Takeover trace: event written (session=%s, duration=%.1fs)", session_id, duration_s)
    except Exception as e:
        logger.warning("Failed to write takeover trace event: %s", e)


@router.get("/status", response_model=VncStatusResponse)
async def vnc_status() -> VncStatusResponse:
    """Get VNC server status and connection info."""
    server = _get_vnc_server()
    if server is None:
        return VncStatusResponse(available=False, status="unavailable", error="VNC module not available")

    if not server.is_available():
        return VncStatusResponse(
            available=False,
            status="unavailable",
            error="VNC requires Linux with DISPLAY, x11vnc, and websockify",
        )

    info = server.get_info()
    return VncStatusResponse(
        available=True,
        status=info.status,
        websocket_port=info.websocket_port,
        password=info.password,
        display_num=info.display_num,
        error=info.error,
    )


@router.post("/start", response_model=VncStatusResponse)
async def vnc_start() -> VncStatusResponse:
    """Start VNC server (lazy). Idempotent."""
    server = _get_vnc_server()
    if server is None:
        raise HTTPException(status_code=501, detail="VNC module not available")

    info = await server.start()
    return VncStatusResponse(
        available=info.status == "running",
        status=info.status,
        websocket_port=info.websocket_port,
        password=info.password,
        display_num=info.display_num,
        error=info.error,
    )


@router.post("/stop")
async def vnc_stop() -> dict[str, str]:
    """Stop VNC server."""
    server = _get_vnc_server()
    if server is None:
        raise HTTPException(status_code=501, detail="VNC module not available")

    await server.stop()
    return {"status": "stopped"}


@router.get("/takeover", response_model=TakeoverResponse)
async def vnc_takeover_state() -> TakeoverResponse:
    """Who holds control right now, and how long the lease has left."""
    coordinator = _get_takeover()
    if coordinator is None:
        raise HTTPException(status_code=501, detail="Takeover module not available")

    info = coordinator.get_info()
    return TakeoverResponse(
        state=info.state,
        started_at=info.started_at,
        timeout_s=info.timeout_s,
        remaining_s=info.remaining_s,
    )


@router.post("/takeover", response_model=TakeoverResponse)
async def vnc_takeover(body: TakeoverRequest | None = None) -> TakeoverResponse:
    """Take control (Agent browser and desktop tools wait), or renew the lease while holding it."""
    coordinator = _get_takeover()
    if coordinator is None:
        raise HTTPException(status_code=501, detail="Takeover module not available")

    reason = body.reason if body else ""
    info = await coordinator.request_takeover(reason=reason)
    return TakeoverResponse(
        state=info.state,
        started_at=info.started_at,
        timeout_s=info.timeout_s,
        remaining_s=info.remaining_s,
    )


@router.post("/resume", response_model=TakeoverResponse)
async def vnc_resume() -> TakeoverResponse:
    """Resume Agent control after takeover."""
    coordinator = _get_takeover()
    if coordinator is None:
        raise HTTPException(status_code=501, detail="Takeover module not available")

    had_pre_snapshot = bool(_pre_takeover_snapshot)
    info = await coordinator.resume_agent()
    return TakeoverResponse(
        state=info.state,
        started_at=info.started_at,
        timeout_s=info.timeout_s,
        remaining_s=info.remaining_s,
        learned=had_pre_snapshot,
    )
