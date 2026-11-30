"""Push a copy's branch and open a pull request: what leaves the machine, with the user's own git account.

[INPUT]
- app.api.session_worktrees.errors::delivery_error, session_error, require_delivery (POS: the HTTP answer of a refusal, the gate)
- app.api.session_worktrees.schemas (POS: data contracts)
- app.services.workspace.session_worktree.deliver (POS: the delivery steps)

[OUTPUT]
- router: push-target, push and pull-request endpoints of one copy

[POS]
Every route here is closed to a connection the server does not trust with the machine's own tools, and to a hosted
deployment: delivery pushes with the git credentials of the person at this machine. A push needs the url the person was
shown by ``push-target``; a remote that points elsewhere by then is refused, so what they confirmed is what is reached.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from myrm_agent_harness.api.git_workspace import DeliveryError

from app.api.session_worktrees.errors import delivery_error, require_delivery, session_error
from app.api.session_worktrees.schemas import (
    PullRequestRequest,
    PullRequestResponse,
    PushRequest,
    PushTargetResponse,
)
from app.services.workspace.session_worktree.deliver import open_pull_request, push_changes, read_push_target
from app.services.workspace.session_worktree.types import SessionWorktreeError

router = APIRouter(dependencies=[Depends(require_delivery)])


@router.get("/push-target", response_model=PushTargetResponse)
async def push_target(chat_id: str, worktree_id: str) -> PushTargetResponse:
    """Where a push of the copy's branch would go, without credentials: what to show before asking to push."""
    try:
        return PushTargetResponse.model_validate(await read_push_target(chat_id, worktree_id))
    except SessionWorktreeError as exc:
        raise session_error(exc) from exc
    except DeliveryError as exc:
        raise delivery_error(exc) from exc


@router.post("/push", response_model=PushTargetResponse)
async def push(chat_id: str, worktree_id: str, body: PushRequest) -> PushTargetResponse:
    """Push the copy's branch to the remote the person was shown. Never forces."""
    try:
        return PushTargetResponse.model_validate(await push_changes(chat_id, worktree_id, expected_url=body.expected_url))
    except SessionWorktreeError as exc:
        raise session_error(exc) from exc
    except DeliveryError as exc:
        raise delivery_error(exc) from exc


@router.post("/pull-request", response_model=PullRequestResponse)
async def pull_request(chat_id: str, worktree_id: str, body: PullRequestRequest) -> PullRequestResponse:
    """Open a pull request of the pushed branch. Without a signed-in ``gh`` the answer says why and links to open one."""
    try:
        return PullRequestResponse.model_validate(
            await open_pull_request(chat_id, worktree_id, base=body.base, title=body.title, body=body.body)
        )
    except SessionWorktreeError as exc:
        raise session_error(exc) from exc
    except DeliveryError as exc:
        raise delivery_error(exc) from exc
