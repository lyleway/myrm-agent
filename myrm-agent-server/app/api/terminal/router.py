"""Terminal HTTP endpoints: say whether a terminal can be opened, open one, list the open ones, end one.

[INPUT]
- myrm_agent_harness.api.terminal::TerminalSize, TerminalUnavailableError (POS: the window of a terminal, the host cannot make one)
- app.api.terminal.gate::connection_unavailable (POS: whether a terminal may be opened for this connection)
- app.api.terminal.schemas::CreateTerminalRequest, TerminalAvailability, TerminalSessionResponse (POS: data contracts)
- app.api.terminal.stream::router (POS: the WebSocket a terminal is watched and typed into through)
- app.services.terminal (POS: what to run, who owns which terminal, how long it is kept)

[OUTPUT]
- router: the terminal endpoints under /terminal

[POS]
HTTP layer of the interactive terminal. It owns status codes and nothing else: what a terminal runs, where and with
which environment is decided by the service layer, and a terminal belongs to the user who opened it. Only a
deployment that gives its users a shell, on a machine that can host one, opens terminals; the availability answer is
the one endpoint that does not refuse the rest, so a client learns why it must fall back to the command console.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from myrm_agent_harness.api.terminal import TerminalSize, TerminalUnavailableError

from app.api.terminal.gate import connection_unavailable
from app.api.terminal.schemas import CreateTerminalRequest, TerminalAvailability, TerminalSessionResponse
from app.api.terminal.stream import router as stream_router
from app.services.terminal import (
    LaunchFailure,
    SessionKind,
    TerminalError,
    TerminalLaunchError,
    TerminalLimitError,
    TerminalNotFoundError,
    Unavailable,
    login_launch,
    shell_launch,
    terminal_manager,
)

router = APIRouter()
router.include_router(stream_router, prefix="/sessions")

_LAUNCH_STATUS: dict[LaunchFailure, int] = {
    LaunchFailure.WORKSPACE_MISSING: 404,
    LaunchFailure.UNKNOWN_BACKEND: 400,
    LaunchFailure.NOT_ALLOWED: 403,
    LaunchFailure.NOT_INSTALLED: 409,
    LaunchFailure.BAD_ACCOUNT: 400,
    LaunchFailure.UNUSABLE: 500,
}


def _user_id(request: Request) -> str:
    return str(request.state.user_id)


UserId = Annotated[str, Depends(_user_id)]


def require_terminal(request: Request) -> None:
    """Refuse when no terminal can be opened for this request.

    403 where the deployment gives no shell or the connection is not one a shell is given to, 503 where this machine
    cannot host one.
    """
    match connection_unavailable(request):
        case Unavailable.DEPLOYMENT:
            raise HTTPException(status_code=403, detail="Terminals are not available in hosted deployments.")
        case Unavailable.REMOTE:
            raise HTTPException(status_code=403, detail="Terminals are not available over a remote connection.")
        case Unavailable.HOST:
            raise HTTPException(status_code=503, detail="This machine cannot open terminals.")


def _http_error(exc: TerminalError | TerminalUnavailableError) -> HTTPException:
    if isinstance(exc, TerminalNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, TerminalLimitError):
        return HTTPException(status_code=429, detail=str(exc))
    if isinstance(exc, TerminalLaunchError):
        return HTTPException(status_code=_LAUNCH_STATUS[exc.reason], detail=str(exc))
    if isinstance(exc, TerminalUnavailableError):
        return HTTPException(status_code=503, detail="This machine cannot open terminals.")
    return HTTPException(status_code=500, detail=str(exc))


@router.get("/availability", response_model=TerminalAvailability)
async def terminal_availability(request: Request) -> TerminalAvailability:
    reason = connection_unavailable(request)
    return TerminalAvailability(available=reason is None, reason=reason)


@router.post(
    "/sessions",
    response_model=TerminalSessionResponse,
    status_code=201,
    dependencies=[Depends(require_terminal)],
)
async def open_terminal_session(body: CreateTerminalRequest, user_id: UserId) -> TerminalSessionResponse:
    """Open a shell in a chat's workspace, or the login of an agent's CLI, and answer with the terminal's id.

    The terminal outlives the connection that watches it: attach to ``/sessions/{id}/stream`` to see and type into it.
    """
    try:
        if body.kind is SessionKind.LOGIN and body.backend is not None:
            launch = await login_launch(body.backend, body.account, remote=body.remote)
        else:
            launch = await shell_launch(body.chat_id)
        session = await terminal_manager().create(
            user_id,
            launch,
            kind=body.kind,
            size=TerminalSize(columns=body.columns, rows=body.rows),
            chat_id=body.chat_id,
            backend=body.backend,
            account=body.account,
        )
    except (TerminalError, TerminalUnavailableError) as exc:
        raise _http_error(exc) from exc
    return TerminalSessionResponse.model_validate(session.info())


@router.get("/sessions", response_model=list[TerminalSessionResponse], dependencies=[Depends(require_terminal)])
async def list_terminal_sessions(user_id: UserId, chat_id: str | None = None) -> list[TerminalSessionResponse]:
    """The user's terminals, oldest first; with ``chat_id``, those opened for that chat."""
    return [TerminalSessionResponse.model_validate(info) for info in terminal_manager().sessions_of(user_id, chat_id=chat_id)]


@router.delete("/sessions/{session_id}", status_code=204, dependencies=[Depends(require_terminal)])
async def end_terminal_session(session_id: str, user_id: UserId) -> Response:
    """End the terminal and everything it started, and forget it."""
    try:
        await terminal_manager().kill(user_id, session_id)
    except TerminalError as exc:
        raise _http_error(exc) from exc
    return Response(status_code=204)
