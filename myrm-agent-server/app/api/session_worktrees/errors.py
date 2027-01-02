"""What the session worktree API answers when a request cannot be done, and the gate for what only a trusted connection may do.

[INPUT]
- myrm_agent_harness.api.git_workspace::DeliveryError, DeliveryFailure (POS: why a delivery step refused or failed)
- app.core.security.host_trust::trust_zone_of (POS: where the authentication middleware says a connection came from)
- app.core.utils.errors::StandardHTTPException (POS: the error envelope every endpoint answers with)
- app.services.workspace.session_worktree (POS: the failures of the service, the connections that may deliver or run a setup command)

[OUTPUT]
- session_error / delivery_error: the HTTP error of a refused service call or delivery step
- refusal: the 403 for an action this connection may not take
- require_delivery: dependency that refuses a connection that may not deliver
- command_unavailable_for: why the setup command is refused to a connection, or ``None``

[POS]
The machine-readable part of an error is its first detail (``field="reason"``, ``issue=<enum value>``): the client picks
its own wording from it and only shows the message when it knows no reason. A refused removal also carries the number of
files it would have lost. Failures of a remote the user pushes to are 424, never 401 or 403, so no client mistakes them
for the user's own session ending.
"""

from __future__ import annotations

from fastapi import Request
from myrm_agent_harness.api.git_workspace import DeliveryError, DeliveryFailure

from app.core.security.host_trust import trust_zone_of
from app.core.utils.errors import StandardHTTPException
from app.schemas.responses import BusinessCode, ErrorDetail
from app.services.workspace.session_worktree.gate import Unavailable, delivery_unavailable, setup_command_unavailable
from app.services.workspace.session_worktree.types import SessionWorktreeError, SessionWorktreeFailure

_FAILED_DEPENDENCY = 424

_SESSION_STATUS: dict[SessionWorktreeFailure, tuple[int, BusinessCode]] = {
    SessionWorktreeFailure.CHAT_NOT_FOUND: (404, BusinessCode.RESOURCE_NOT_FOUND),
    SessionWorktreeFailure.NOT_FOUND: (404, BusinessCode.RESOURCE_NOT_FOUND),
    SessionWorktreeFailure.CHAT_BUSY: (409, BusinessCode.RESOURCE_CONFLICT),
    SessionWorktreeFailure.INCOGNITO_CHAT: (409, BusinessCode.RESOURCE_CONFLICT),
    SessionWorktreeFailure.DIRECTORY_MISSING: (409, BusinessCode.RESOURCE_CONFLICT),
    SessionWorktreeFailure.UNREADABLE: (409, BusinessCode.RESOURCE_CONFLICT),
    SessionWorktreeFailure.UNDELIVERED_WORK: (409, BusinessCode.RESOURCE_CONFLICT),
    SessionWorktreeFailure.FORK_NOT_ISOLATED: (409, BusinessCode.RESOURCE_CONFLICT),
    SessionWorktreeFailure.REMOVE_FAILED: (500, BusinessCode.INTERNAL_ERROR),
}

_DELIVERY_STATUS: dict[DeliveryFailure, tuple[int, BusinessCode]] = {
    DeliveryFailure.EMPTY_MESSAGE: (400, BusinessCode.VALIDATION_ERROR),
    DeliveryFailure.INVALID_BRANCH: (400, BusinessCode.VALIDATION_ERROR),
    DeliveryFailure.NOTHING_TO_COMMIT: (409, BusinessCode.RESOURCE_CONFLICT),
    DeliveryFailure.DETACHED_HEAD: (409, BusinessCode.RESOURCE_CONFLICT),
    DeliveryFailure.UNFINISHED_OPERATION: (409, BusinessCode.RESOURCE_CONFLICT),
    DeliveryFailure.NO_REMOTE: (409, BusinessCode.RESOURCE_CONFLICT),
    DeliveryFailure.UNSUPPORTED_REMOTE: (409, BusinessCode.RESOURCE_CONFLICT),
    DeliveryFailure.LFS_UNSUPPORTED: (409, BusinessCode.RESOURCE_CONFLICT),
    DeliveryFailure.REMOTE_CHANGED: (409, BusinessCode.RESOURCE_CONFLICT),
    DeliveryFailure.REJECTED: (409, BusinessCode.RESOURCE_CONFLICT),
    DeliveryFailure.UNSAFE_REPOSITORY: (409, BusinessCode.RESOURCE_CONFLICT),
    DeliveryFailure.PR_EXISTS: (409, BusinessCode.RESOURCE_CONFLICT),
    DeliveryFailure.AUTH_REQUIRED: (_FAILED_DEPENDENCY, BusinessCode.EXTERNAL_SERVICE_ERROR),
    DeliveryFailure.NETWORK: (_FAILED_DEPENDENCY, BusinessCode.EXTERNAL_SERVICE_ERROR),
    DeliveryFailure.TIMEOUT: (_FAILED_DEPENDENCY, BusinessCode.EXTERNAL_SERVICE_ERROR),
    DeliveryFailure.GH_MISSING: (_FAILED_DEPENDENCY, BusinessCode.EXTERNAL_SERVICE_ERROR),
    DeliveryFailure.GH_UNAUTHENTICATED: (_FAILED_DEPENDENCY, BusinessCode.EXTERNAL_SERVICE_ERROR),
    DeliveryFailure.ERROR: (500, BusinessCode.INTERNAL_ERROR),
}

_UNAVAILABLE_MESSAGE: dict[Unavailable, str] = {
    Unavailable.DEPLOYMENT: "This is not available in hosted deployments.",
    Unavailable.REMOTE: "This is not available over a remote connection.",
}


def session_error(exc: SessionWorktreeError) -> StandardHTTPException:
    status, code = _SESSION_STATUS[exc.reason]
    details = [ErrorDetail(field="reason", issue=exc.reason.value)]
    if exc.files:
        details.append(ErrorDetail(field="files", issue=str(exc.files)))
    return StandardHTTPException(status, code, str(exc), details)


def delivery_error(exc: DeliveryError) -> StandardHTTPException:
    status, code = _DELIVERY_STATUS[exc.reason]
    return StandardHTTPException(status, code, str(exc), [ErrorDetail(field="reason", issue=exc.reason.value)])


def refusal(unavailable: Unavailable) -> StandardHTTPException:
    return StandardHTTPException(
        403,
        BusinessCode.PERMISSION_DENIED,
        _UNAVAILABLE_MESSAGE[unavailable],
        [ErrorDetail(field="reason", issue=unavailable.value)],
    )


def require_delivery(request: Request) -> None:
    """Refuse a connection that may not use the user's git account and ``gh`` login: 403 with the reason."""
    if (unavailable := delivery_unavailable(trust_zone_of(request))) is not None:
        raise refusal(unavailable)


def command_unavailable_for(request: Request) -> Unavailable | None:
    return setup_command_unavailable(trust_zone_of(request))
