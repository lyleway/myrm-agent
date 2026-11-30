"""The conversations external agents saved on this machine: which agents keep some, a page of them, bring one into a chat.

[INPUT]
- app.core.security.host_trust::trust_zone_of (POS: where the authentication middleware says a connection came from)
- app.core.utils.errors::StandardHTTPException (POS: the error envelope every endpoint answers with)
- app.services.external_agents.session_import (POS: the agents whose saved conversations can be read, the listing, the import, and the gate)
- .sessions_schemas (POS: the data contracts of this API)

[OUTPUT]
- router: saved-session endpoints, mounted under /external-agents/sessions

[POS]
外部 Agent 本机会话导入 HTTP 层。会话是机主家目录里的文件，只对用户自己的机器与受信连接开放（托管部署、远程连接都不开放）。
`/agents` 永远回答 200 并带上 `available`，客户端据此决定要不要显示入口；其余接口被拒时回 409（附 `reason`），不回 403：
前端把任何 403 当作登录失效而强制登出，一个「这里不开放」的答复不能把用户登出。读不到 Agent 的存储（CLI 没应答、文件不可读）
回 424，同样不是用户自己的会话出了问题。
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Query, Request

from app.core.security.host_trust import trust_zone_of
from app.core.utils.errors import StandardHTTPException
from app.schemas.responses import BusinessCode, ErrorDetail
from app.services.external_agents.session_import import (
    SessionImportError,
    SessionImportFailure,
    Unavailable,
    import_agent_session,
    import_unavailable,
    importable_agent,
    importable_agents,
    list_agent_sessions,
)

from .sessions_schemas import (
    ImportSessionRequest,
    ImportSessionResponse,
    SavedSessionsResponse,
    SessionAgentResponse,
    SessionAgentsResponse,
)

router = APIRouter()

# A page is whatever a source gives, up to what every source clamps a request to.
_DEFAULT_PAGE: Final = 50
_MAX_PAGE: Final = 200
_FAILED_DEPENDENCY: Final = 424

_STATUS: Final[dict[SessionImportFailure, tuple[int, BusinessCode]]] = {
    SessionImportFailure.AGENT_NOT_FOUND: (404, BusinessCode.RESOURCE_NOT_FOUND),
    SessionImportFailure.SESSION_NOT_FOUND: (404, BusinessCode.RESOURCE_NOT_FOUND),
    SessionImportFailure.FOLDER_REQUIRED: (400, BusinessCode.VALIDATION_ERROR),
    SessionImportFailure.INVALID_FOLDER: (400, BusinessCode.VALIDATION_ERROR),
    SessionImportFailure.INVALID_CURSOR: (400, BusinessCode.VALIDATION_ERROR),
    SessionImportFailure.UNSUPPORTED: (409, BusinessCode.RESOURCE_CONFLICT),
    SessionImportFailure.IN_USE_BY_TASK: (409, BusinessCode.RESOURCE_CONFLICT),
    SessionImportFailure.EMPTY: (409, BusinessCode.RESOURCE_CONFLICT),
    SessionImportFailure.TOO_LARGE: (409, BusinessCode.RESOURCE_CONFLICT),
    SessionImportFailure.SOURCE_UNAVAILABLE: (_FAILED_DEPENDENCY, BusinessCode.EXTERNAL_SERVICE_ERROR),
}

_UNAVAILABLE_MESSAGE: Final[dict[Unavailable, str]] = {
    Unavailable.DEPLOYMENT: "Saved sessions cannot be brought in on a hosted deployment.",
    Unavailable.REMOTE: "Saved sessions cannot be brought in over a remote connection.",
}


def _error(exc: SessionImportError) -> StandardHTTPException:
    status, code = _STATUS[exc.reason]
    return StandardHTTPException(status, code, str(exc), [ErrorDetail(field="reason", issue=exc.reason.value)])


def _require_import(request: Request) -> None:
    if (unavailable := import_unavailable(trust_zone_of(request))) is not None:
        raise StandardHTTPException(
            409,
            BusinessCode.RESOURCE_CONFLICT,
            _UNAVAILABLE_MESSAGE[unavailable],
            [ErrorDetail(field="reason", issue=unavailable.value)],
        )


@router.get("/agents")
async def list_session_agents(request: Request) -> SessionAgentsResponse:
    """The agents that keep conversations to bring in, or why this connection may not ask."""
    if (unavailable := import_unavailable(trust_zone_of(request))) is not None:
        return SessionAgentsResponse(available=False, reason=unavailable, agents=[])
    return SessionAgentsResponse(
        available=True, reason=None, agents=[SessionAgentResponse.of(agent) for agent in await importable_agents()]
    )


@router.get("")
async def list_saved_sessions(
    request: Request,
    agent: Annotated[str, Query(min_length=1)],
    folder: Annotated[str | None, Query()] = None,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=_MAX_PAGE)] = _DEFAULT_PAGE,
) -> SavedSessionsResponse:
    """A page of the conversations ``agent`` saved, most recently used first, each marked with the chat that holds it."""
    _require_import(request)
    try:
        listing = await list_agent_sessions(await importable_agent(agent), folder=folder, limit=limit, cursor=cursor)
    except SessionImportError as exc:
        raise _error(exc) from exc
    return SavedSessionsResponse.of(listing)


@router.post("/import")
async def import_saved_session(request: Request, body: ImportSessionRequest) -> ImportSessionResponse:
    """Bring one saved conversation into a chat, or return the chat that holds it already."""
    _require_import(request)
    try:
        imported = await import_agent_session(await importable_agent(body.agent), body.session_id, folder=body.folder)
    except SessionImportError as exc:
        raise _error(exc) from exc
    return ImportSessionResponse.of(imported)
