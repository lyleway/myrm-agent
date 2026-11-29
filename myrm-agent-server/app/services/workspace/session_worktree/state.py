"""Read where each copy of a chat stands and what it changed.

[INPUT]
- myrm_agent_harness.api.git_workspace (POS: repository status, commits made, changed files as text)
- .guard (POS: whether git reads the copy as a repository of its own)
- .store (POS: the stored copies, and the guards for a copy a request names)

[OUTPUT]
- list_states: every copy of a chat as it is on disk now
- diff_of: the changed files of one copy as text, since its last commit or since it began

[POS]
Read-only. A copy whose directory was deleted by hand, or that git cannot read, is reported as such instead of failing the
whole list, so the panel can still offer to remove it. A copy that lost its ``.git`` file is read as unreadable, not as the
repository around it.
"""

from __future__ import annotations

import asyncio
import os

from myrm_agent_harness.api.git_workspace import FileDiff, change_diffs, commits_ahead, repository_status

from app.database.dto import ChatWorktreeDTO

from .guard import is_own_status, require_own_repository
from .store import list_records, require_directory, require_record
from .types import SessionWorktreeError, SessionWorktreeFailure, WorktreeState

# How many copies are read at once: each read starts a few git processes.
_CONCURRENT_READS = 4


async def _read(record: ChatWorktreeDTO) -> WorktreeState:
    if not await asyncio.to_thread(os.path.isdir, record.path):
        return WorktreeState(record, present=False, readable=False)
    try:
        status = await repository_status(record.path)
        if status is None or not is_own_status(status, record.path):
            return WorktreeState(record, present=True, readable=False)
        commits = await commits_ahead(record.path, "HEAD", record.base_commit)
    except OSError:  # git could not run safely, or ran out of time
        return WorktreeState(record, present=True, readable=False)
    return WorktreeState(
        record,
        present=True,
        readable=True,
        head=status.head,
        upstream=status.upstream,
        ahead=status.ahead,
        behind=status.behind,
        commits=commits,
        files=status.files,
        files_truncated=status.truncated,
    )


async def list_states(chat_id: str) -> list[WorktreeState]:
    records = await list_records(chat_id)
    gate = asyncio.Semaphore(_CONCURRENT_READS)

    async def bounded(record: ChatWorktreeDTO) -> WorktreeState:
        async with gate:
            return await _read(record)

    return list(await asyncio.gather(*(bounded(record) for record in records)))


async def diff_of(chat_id: str, worktree_id: str, *, since_start: bool) -> tuple[tuple[FileDiff, ...], bool]:
    """The changed files of a copy as before and after text, and whether more changed than were read. ``since_start``
    includes what was committed in the copy; otherwise only what is not committed yet."""
    record = await require_record(chat_id, worktree_id)
    path = require_directory(record)
    await require_own_repository(path)
    try:
        return await change_diffs(path, base=record.base_commit if since_start else "HEAD")
    except OSError as exc:
        raise SessionWorktreeError(SessionWorktreeFailure.UNREADABLE, str(exc)) from exc
