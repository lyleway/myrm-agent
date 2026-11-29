"""Give a chat worktrees of its own, see where they stand, read what they changed, commit it, and remove them.

[INPUT]
- app.api.session_worktrees.errors::session_error, delivery_error, command_unavailable_for (POS: the HTTP answer of a refusal)
- app.api.session_worktrees.schemas (POS: data contracts)
- app.services.workspace.session_worktree (POS: isolate, read, commit and remove the copies of a chat)

[OUTPUT]
- router: list, isolate, diff, commit and remove endpoints of one chat's worktrees

[POS]
HTTP layer only: it owns status codes and decides whether the user's setup command may run for this connection; what a
copy is, where it lives and what removal keeps is the service's. Everything here changes nothing outside the host, so
every connection that can reach the chat may use it.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from myrm_agent_harness.api.git_workspace import DeliveryError

from app.api.session_worktrees.errors import command_unavailable_for, delivery_error, session_error
from app.api.session_worktrees.schemas import (
    CommitRequest,
    CommitResponse,
    DiffResponse,
    DiffScope,
    FileDiffResponse,
    IsolationResponse,
    RemovalResponse,
    WorktreeListResponse,
    isolation_response,
    state_response,
)
from app.core.security.host_trust import trust_zone_of
from app.services.workspace.session_worktree.deliver import commit_changes
from app.services.workspace.session_worktree.gate import delivery_unavailable
from app.services.workspace.session_worktree.isolate import isolate_chat
from app.services.workspace.session_worktree.remove import remove_copy
from app.services.workspace.session_worktree.state import diff_of, list_states
from app.services.workspace.session_worktree.types import SessionWorktreeError

router = APIRouter()


@router.get("", response_model=WorktreeListResponse)
async def list_worktrees(chat_id: str, request: Request) -> WorktreeListResponse:
    """The chat's copies, each with its branch, its commits and the files it changed."""
    return WorktreeListResponse(
        worktrees=[state_response(state) for state in await list_states(chat_id)],
        delivery_unavailable=delivery_unavailable(trust_zone_of(request)),
    )


@router.post("", response_model=IsolationResponse)
async def isolate_worktrees(chat_id: str, request: Request) -> IsolationResponse:
    """Give the chat a copy of every repository it works in and point it at them.

    A copy starts from the last commit, so the uncommitted edits of the folder itself are not in it: the answer counts
    them per repository. A repository that is not one, or has no commit yet, is skipped and the agent keeps working in it.
    """
    try:
        result = await isolate_chat(chat_id, with_command=command_unavailable_for(request) is None)
    except SessionWorktreeError as exc:
        raise session_error(exc) from exc
    return isolation_response(result)


@router.get("/{worktree_id}/diff", response_model=DiffResponse)
async def diff_worktree(chat_id: str, worktree_id: str, scope: DiffScope = DiffScope.SINCE_START) -> DiffResponse:
    """What a copy changed as before and after text: everything since it began, or only what is not committed yet."""
    try:
        files, more = await diff_of(chat_id, worktree_id, since_start=scope is DiffScope.SINCE_START)
    except SessionWorktreeError as exc:
        raise session_error(exc) from exc
    return DiffResponse(files=[FileDiffResponse.model_validate(file) for file in files], more=more)


@router.post("/{worktree_id}/commit", response_model=CommitResponse)
async def commit_worktree(chat_id: str, worktree_id: str, body: CommitRequest) -> CommitResponse:
    """Commit everything the copy changed, on the copy's own branch."""
    try:
        return CommitResponse.model_validate(await commit_changes(chat_id, worktree_id, body.message))
    except SessionWorktreeError as exc:
        raise session_error(exc) from exc
    except DeliveryError as exc:
        raise delivery_error(exc) from exc


@router.delete("/{worktree_id}", response_model=RemovalResponse)
async def delete_worktree(chat_id: str, worktree_id: str, discard: bool = False) -> RemovalResponse:
    """Remove a copy and point the chat back at its repository.

    Refused with the number of uncommitted files while there are any, unless ``discard`` says to lose them. Commits made
    in the copy stay on its branch in the repository.
    """
    try:
        return RemovalResponse.model_validate(await remove_copy(chat_id, worktree_id, discard=discard))
    except SessionWorktreeError as exc:
        raise session_error(exc) from exc
