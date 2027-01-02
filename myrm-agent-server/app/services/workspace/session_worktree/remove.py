"""Take a chat's copy away: at the user's request, when the chat is deleted, and for copies nobody owns any more.

[INPUT]
- myrm_agent_harness.api.git_workspace (POS: remove a worktree, tell what a branch holds, save uncommitted work, rescue detached HEAD)
- app.services.workspace.git_identity::AGENT_IDENTITY (POS: the author of the commit that saves a deleted chat's work)
- .paths / .store / .guard / .lock / .hold / .types (POS: what the host owns, the stored copies, that a copy is a repository of its own, one operation at a time per chat with no turn running)
- app.services.chat.chat_todo_sync::chat_list_folder, seed_todos_in_workspace (POS: the chat's list, which follows the folder it moves back to)
- app.services.infra.sandbox_cleanup::reclaim_unused_sandboxes (POS: removes a kept sandbox once no copy and no chat depends on it)

[OUTPUT]
- remove_copy: remove one copy at the user's request and point the chat back at the repository
- dispose_chat_worktrees: remove every copy of chats that are gone, saving what they changed on their branch first
- sweep_orphans: the same for the chats that are gone but still hold copies, then reclaims the sandboxes those copies kept

[POS]
No removal loses work silently. The user's removal refuses a copy that has uncommitted files unless they chose to discard
them. A deleted chat's uncommitted files are committed to its branch first and a copy that cannot be saved is kept for the
next sweep. The branch itself goes only when no commit would be lost with it: every commit it holds is on another
branch, remote or tag. A record that points outside the directory the host owns is never acted on.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
from collections.abc import Callable, Iterable

from myrm_agent_harness.api.git_workspace import (
    attach_branch,
    branch_only_commits,
    commit_if_dirty,
    delete_branch,
    head_branch,
    head_only_commits,
    prune_worktrees,
    remove_worktree,
    repository_status,
    unfinished_operation,
    unused_branch_name,
    worktree_is_dirty,
)

from app.database.dto import ChatDTO, ChatWorktreeDTO
from app.services.chat.chat_todo_sync import chat_list_folder, seed_todos_in_workspace
from app.services.infra.sandbox_cleanup import reclaim_unused_sandboxes
from app.services.workspace.git_identity import AGENT_IDENTITY

from .guard import is_own_repository, is_own_status
from .hold import hold_chat_folders
from .lock import chat_lock
from .paths import first_of_each_path, is_session_worktree_path, remap
from .store import delete_record, list_records, orphaned_chat_ids, repoint_chat, require_record
from .types import RemovalResult, SessionWorktreeError, SessionWorktreeFailure

logger = logging.getLogger(__name__)

_SAVE_MESSAGE = "Save the work of a deleted chat"


async def _refuse_edits(record: ChatWorktreeDTO) -> None:
    """Refuse to remove a copy whose uncommitted files would be lost. A copy git cannot read counts as holding some."""
    if not await asyncio.to_thread(os.path.isdir, record.path):
        return
    try:
        status = await repository_status(record.path)
    except OSError:
        status = None
    if status is None or not is_own_status(status, record.path):
        raise SessionWorktreeError(SessionWorktreeFailure.UNREADABLE)
    if status.dirty:
        raise SessionWorktreeError(SessionWorktreeFailure.UNDELIVERED_WORK, files=len(status.files))


async def _delete_directory(record: ChatWorktreeDTO) -> None:
    """Delete the copy's directory and the repository's registration of it. Git does both for a copy it knows; one it
    refuses (unregistered, damaged) is a directory the host made itself, so the host deletes it."""
    await remove_worktree(record.source_root, record.path, context="session")
    try:
        if await asyncio.to_thread(os.path.lexists, record.path):
            await asyncio.to_thread(shutil.rmtree, record.path)
    except OSError as exc:
        raise SessionWorktreeError(SessionWorktreeFailure.REMOVE_FAILED, str(exc)) from exc
    await prune_worktrees(record.source_root)


async def _rescue_detached(record: ChatWorktreeDTO, *, save_edits: bool) -> str | None:
    """Attach a rescue branch when a detached copy holds commits (or edits when *save_edits* is true).

    Raises ``SessionWorktreeError(REMOVE_FAILED)`` when an unfinished operation is in progress or creating the rescue
    branch fails, so callers keep the directory intact instead of dropping commits silently.
    """
    if not await asyncio.to_thread(os.path.isdir, record.path) or not await is_own_repository(record.path):
        return None
    if await head_branch(record.path) is not None:
        return None
    if (op := await unfinished_operation(record.path)) is not None:
        raise SessionWorktreeError(SessionWorktreeFailure.REMOVE_FAILED, f"unfinished operation: {op}")
    only = await head_only_commits(record.path)
    needs_rescue = only != 0 or (save_edits and await worktree_is_dirty(record.path))
    if not needs_rescue:
        return None
    try:
        name = await unused_branch_name(record.source_root, f"{record.branch}-detached")
    except (OSError, ValueError) as exc:
        raise SessionWorktreeError(SessionWorktreeFailure.REMOVE_FAILED, str(exc)) from exc
    if not await attach_branch(record.path, name):
        raise SessionWorktreeError(SessionWorktreeFailure.REMOVE_FAILED, f"could not attach {name}")
    return name


async def _settle_branch(record: ChatWorktreeDTO, *, rescued: str | None = None) -> RemovalResult:
    """Delete the branch when nothing is lost with it; otherwise leave it in the repository and say so."""
    if not await asyncio.to_thread(os.path.isdir, record.source_root):
        return RemovalResult(None, 0)
    only = await branch_only_commits(record.source_root, record.branch)
    if only == 0:
        await delete_branch(record.source_root, record.branch)
    if rescued is not None:
        rescued_only = await branch_only_commits(record.source_root, rescued)
        return RemovalResult(rescued, rescued_only or 0)
    if only == 0:
        return RemovalResult(None, 0)
    return RemovalResult(record.branch, only or 0)


def _restoring(record: ChatWorktreeDTO) -> Callable[[ChatDTO], dict[str, object]]:
    """The chat's updates that point its folders back at the repository the copy was cut from."""

    def edit(chat: ChatDTO) -> dict[str, object]:
        updates: dict[str, object] = {}
        workspace = chat.workspace_dir
        if workspace and (back := remap(workspace, record.path, record.source_root)) is not None:
            # A copy that held the working directory gives it back as it was before, which may have been no own folder.
            updates["workspace_dir"] = record.previous_workspace_dir if record.workspace_subpath is not None else back
        roots = [dict(root) for root in chat.session_access_roots or []]
        for root in roots:
            path = str(root.get("path", ""))
            if os.path.isabs(path) and (back := remap(path, record.path, record.source_root)) is not None:
                root["path"] = back
        if (kept := first_of_each_path(roots)) != list(chat.session_access_roots or []):
            updates["session_access_roots"] = kept
        return updates

    return edit


async def remove_copy(chat_id: str, worktree_id: str, *, discard: bool) -> RemovalResult:
    """Remove one copy of a chat and point the chat's folders back at the repository.

    Refuses with ``UNDELIVERED_WORK`` while the copy has uncommitted files, unless ``discard`` says to lose them. The
    commits made in the copy stay on its branch, in the repository. The chat's list goes with its folder: the list the
    copy held is deleted with the copy, and the repository gets the list its branch holds.
    """
    async with chat_lock(chat_id), hold_chat_folders(chat_id):
        record = await require_record(chat_id, worktree_id)
        if not is_session_worktree_path(record.path):
            raise SessionWorktreeError(SessionWorktreeFailure.NOT_FOUND)
        if not discard:
            await _refuse_edits(record)
        rescued = await _rescue_detached(record, save_edits=False)
        # Read before the copy is deleted: the folder the chat works in is the copy until the repoint.
        list_folder = await chat_list_folder(chat_id)
        await _delete_directory(record)
        await repoint_chat(chat_id, _restoring(record), drop_record=record.id)
        if await chat_list_folder(chat_id) != list_folder:
            # Inside the hold, as in isolation: no turn runs while the folder moves.
            await seed_todos_in_workspace(chat_id, caller_holds_chat=True)
        return await _settle_branch(record, rescued=rescued)


async def _saved(record: ChatWorktreeDTO) -> bool:
    """True when the copy holds nothing unsaved: its directory is gone, it is clean, or its changes are committed now."""
    if not await asyncio.to_thread(os.path.isdir, record.path):
        return True
    # A copy that lost its .git file would commit the repository around it, not its own files.
    if not await is_own_repository(record.path):
        logger.warning("Kept the session worktree %s: its changes could not be saved", record.path)
        return False
    try:
        await _rescue_detached(record, save_edits=True)
    except SessionWorktreeError as exc:
        logger.warning("Kept the session worktree %s: %s", record.path, exc)
        return False
    if await commit_if_dirty(record.path, message=_SAVE_MESSAGE, identity=AGENT_IDENTITY):
        return True
    logger.warning("Kept the session worktree %s: its changes could not be saved", record.path)
    return False


async def _dispose(record: ChatWorktreeDTO) -> None:
    if is_session_worktree_path(record.path):
        if not await _saved(record):
            return
        await _delete_directory(record)
        await _settle_branch(record)
    await delete_record(record.id)


async def dispose_chat_worktrees(chat_ids: Iterable[str]) -> None:
    """Remove the copies of chats that no longer exist. What a copy changed is committed to its branch first, so deleting a
    chat never deletes work; a copy that cannot be saved or removed is kept and tried again by the next sweep."""
    for chat_id in chat_ids:
        async with chat_lock(chat_id):
            for record in await list_records(chat_id):
                try:
                    await _dispose(record)
                except Exception:
                    logger.warning("Could not remove the session worktree %s", record.path, exc_info=True)


async def sweep_orphans() -> None:
    """Remove the copies of chats that are gone: a deletion that was cut short or whose teardown failed leaves them.

    A sandbox kept only because one of those copies shares files with it goes with the copy, once no chat or other copy
    depends on it either.
    """
    await dispose_chat_worktrees(await orphaned_chat_ids())
    await reclaim_unused_sandboxes()
