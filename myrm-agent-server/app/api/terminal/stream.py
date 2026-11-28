"""The WebSocket a terminal is watched and typed into through.

Protocol (the path is ``/terminal/sessions/{id}/stream``):
  1. The client opens the socket; the server sends the output the terminal has produced so far in one binary frame
     (a terminal emulator replays it into the same picture), then the output as it comes, one binary frame per chunk.
  2. The client sends what the user types as binary frames and a resize as the text frame
     ``{"type": "resize", "columns": 120, "rows": 30}``. It sends its size once the socket is open: the terminal was
     opened with the size the client had when it asked.
  3. When the process ends the server sends the text frame ``{"type": "exit", "exit_code": 0}`` and closes (1000).
  4. A client that does not read the output as fast as the terminal writes it is closed with 1013 and attaches again;
     a terminal that does not exist is closed with 4404, a connection that is offered no terminal (a deployment
     without a shell, a remote connection) with 4403, a malformed control frame with 1007.

Closing the socket never ends the terminal: it keeps running, and reading, until it is ended or its time is up.

[INPUT]
- myrm_agent_harness.api.terminal::TerminalSize (POS: the window of a terminal)
- app.api.terminal.gate::connection_unavailable (POS: whether a terminal may be opened for this connection)
- app.api.terminal.schemas::ResizeFrame (POS: the control frame of a resize)
- app.core.infra.ws_origin_guard::verify_ws_origin (POS: refuses a browser page of another origin)
- app.services.terminal (POS: the registry of open terminals and what a client attaches to)

[OUTPUT]
- router: the stream route, mounted by the terminal router

[POS]
Transport of the interactive terminal. The terminal itself never waits for this socket: output is queued for it up to a
limit and the client is dropped past it (see ``Attachment``), so a stalled page cannot stop the shell or grow the server.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from myrm_agent_harness.api.terminal import TerminalSize
from pydantic import ValidationError

from app.api.terminal.gate import connection_unavailable
from app.api.terminal.schemas import ResizeFrame
from app.core.infra.ws_origin_guard import verify_ws_origin
from app.services.terminal import TerminalNotFoundError, TerminalSession, terminal_manager
from app.services.terminal.attachment import Attachment

logger = logging.getLogger(__name__)

router = APIRouter()

_WS_CLOSE_NORMAL = 1000
_WS_CLOSE_INVALID_FRAME = 1007
_WS_CLOSE_TRY_AGAIN = 1013
_WS_CLOSE_NOT_AVAILABLE = 4403
_WS_CLOSE_NOT_FOUND = 4404

# What a socket that is closed, or whose peer is gone, raises on the next call; the end of a connection, not a failure.
_CONNECTION_ENDED = (WebSocketDisconnect, RuntimeError, OSError)


@router.websocket("/{session_id}/stream")
async def stream_terminal(ws: WebSocket, session_id: str) -> None:
    if not await verify_ws_origin(ws):
        return
    # Accepted first: a socket closed before the handshake completes is answered with a plain HTTP 403, and a browser
    # then reports 1006, which a client cannot tell from a network failure and retries.
    await ws.accept()
    if connection_unavailable(ws) is not None:
        await ws.close(code=_WS_CLOSE_NOT_AVAILABLE, reason="Terminals are not available")
        return
    try:
        session = terminal_manager().get(str(ws.state.user_id), session_id)
    except TerminalNotFoundError:
        await ws.close(code=_WS_CLOSE_NOT_FOUND, reason="Terminal not found")
        return

    attachment = session.attach()
    receiver = asyncio.create_task(_receive_input(ws, session, attachment), name=f"terminal-receive-{session_id}")
    try:
        await _send_output(ws, attachment)
    finally:
        # Nothing here may wait: this also runs when the server cancels the handler, and the terminal must be let go of.
        session.detach(attachment)
        receiver.cancel()
    # A handler that returns with the socket open makes the server drop the connection, which a browser reports as 1006.
    with contextlib.suppress(*_CONNECTION_ENDED):
        await ws.close(code=_WS_CLOSE_NORMAL)


async def _send_output(ws: WebSocket, attachment: Attachment) -> None:
    """Send the output until it ends, then say why: the process exited, or the client fell too far behind.

    It also ends, silently, when the attachment is closed because the client has gone.
    """
    try:
        if attachment.replay:
            await ws.send_bytes(attachment.replay)
        async for chunk in attachment:
            await ws.send_bytes(chunk)
        if attachment.dropped:
            await ws.close(code=_WS_CLOSE_TRY_AGAIN, reason="Output was not read fast enough; attach again")
        elif attachment.exit_code is not None:
            await ws.send_text(json.dumps({"type": "exit", "exit_code": attachment.exit_code}))
            await ws.close(code=_WS_CLOSE_NORMAL)
    except _CONNECTION_ENDED:
        return


async def _receive_input(ws: WebSocket, session: TerminalSession, attachment: Attachment) -> None:
    """Type what arrives into the terminal and apply the resizes, until the client goes or sends a bad frame.

    The attachment is closed on the way out, which ends the output side: a client that cannot be heard from is not sent to.
    """
    try:
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                return
            if (data := message.get("bytes")) is not None:
                try:
                    await session.write(data)
                except BrokenPipeError:
                    # The process has ended: the output side reports it, keys typed since have nowhere to go.
                    continue
            elif (text := message.get("text")) is not None:
                frame = _resize_frame(text)
                if frame is None:
                    await ws.close(code=_WS_CLOSE_INVALID_FRAME, reason="Invalid control frame")
                    return
                session.resize(TerminalSize(columns=frame.columns, rows=frame.rows))
    except _CONNECTION_ENDED:
        return
    finally:
        attachment.close()


def _resize_frame(text: str) -> ResizeFrame | None:
    """The resize ``text`` holds, or ``None`` when it is anything else."""
    try:
        return ResizeFrame.model_validate_json(text)
    except ValidationError:
        return None
