"""Deliver the work of a chat's copy: commit it, push its branch, open a pull request.

[INPUT]
- myrm_agent_harness.api.git_workspace (POS: commit, push and pull request with the user's own git credentials)
- app.services.workspace.git_identity::AGENT_IDENTITY (POS: the author when the repository has none)
- .store / .guard / .lock (POS: the stored copy a request names, that it is a repository of its own, one operation at a time per chat)

[OUTPUT]
- commit_changes / read_push_target / push_changes / open_pull_request: one delivery step each

[POS]
Each step is a person's decision, taken from the panel after they were shown what it does; no agent tool calls these. Who
may take it (a local machine, not a deployment the network reaches) is decided where the request arrives, not here. The
steps of one chat run one at a time, so a removal cannot take the directory away while a push runs.
"""

from __future__ import annotations

from myrm_agent_harness.api.git_workspace import (
    CommitResult,
    DeliveryError,
    DeliveryFailure,
    PullRequestResult,
    PushTarget,
    commit_all,
    create_pull_request,
    push_branch,
    resolve_push_target,
)

from app.database.dto import ChatWorktreeDTO
from app.services.workspace.git_identity import AGENT_IDENTITY

from .guard import require_own_repository
from .lock import chat_lock
from .store import require_directory, require_record


async def _copy(chat_id: str, worktree_id: str) -> tuple[ChatWorktreeDTO, str]:
    """The stored copy and its directory; refused when the directory is gone or no longer a repository of its own."""
    record = await require_record(chat_id, worktree_id)
    path = require_directory(record)
    await require_own_repository(path)
    return record, path


async def commit_changes(chat_id: str, worktree_id: str, message: str) -> CommitResult:
    """Commit everything the copy changed. Refuses with ``NOTHING_TO_COMMIT`` when it is clean."""
    async with chat_lock(chat_id):
        _, path = await _copy(chat_id, worktree_id)
        committed = await commit_all(path, message, identity=AGENT_IDENTITY)
    if committed is None:
        raise DeliveryError(DeliveryFailure.NOTHING_TO_COMMIT)
    return committed


async def read_push_target(chat_id: str, worktree_id: str) -> PushTarget:
    """Where a push of the copy's branch would go; what the person is shown before they agree to it."""
    _, path = await _copy(chat_id, worktree_id)
    return await resolve_push_target(path)


async def push_changes(chat_id: str, worktree_id: str, *, expected_url: str) -> PushTarget:
    """Push the copy's branch to the remote the person was shown; a remote that points elsewhere now is refused."""
    async with chat_lock(chat_id):
        _, path = await _copy(chat_id, worktree_id)
        return await push_branch(path, expected_url=expected_url)


async def open_pull_request(chat_id: str, worktree_id: str, *, base: str | None, title: str, body: str) -> PullRequestResult:
    """Open a pull request of the pushed branch into ``base``, by default the branch the copy was cut from."""
    async with chat_lock(chat_id):
        record, path = await _copy(chat_id, worktree_id)
        target = base or record.base_branch
        if not target:
            raise DeliveryError(DeliveryFailure.INVALID_BRANCH, "no base branch")
        return await create_pull_request(path, base=target, title=title, body=body)
