"""Give a chat a git worktree of its own for every repository it works in.

[INPUT]
- myrm_agent_harness.api.git_workspace (POS: worktrees, repository status, branch names, preparing a new worktree)
- app.services.chat.effective_workspace::resolve_effective_chat_workspace (POS: the folder a run of the chat works in)
- app.services.chat.chat_todo_sync::chat_list_folder, seed_todos_in_workspace (POS: the chat's list, which follows the folder it moves to)
- app.services.agent.session_access_service::access_roots_from_json (POS: the extra folders a chat holds)
- .paths / .settings / .store / .guard / .lock / .hold / .types (POS: where copies live, how a new one is prepared, what is stored, that a parent's copy is a repository of its own, one change at a time with no turn running)

[OUTPUT]
- isolate_chat: make a copy of every repository the chat works in and point the chat at the copies

[POS]
Isolating is idempotent: a repository that already has a copy keeps it, and only the repositories without one are cut.
A copy starts from the last commit of its repository, so the edits an uncommitted folder holds are not in it; the result
says how many files that is. The chat row is rewritten last, after every copy exists, and a record is stored before its
directory is made, so an interrupted run leaves records that the removal and the teardown know how to clean up.
When the folder the chat works in moves to a copy, its list is written into that copy from the plan its branch holds, still
inside the hold, so the agent finds the list where it now runs.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from myrm_agent_harness.api.git_workspace import (
    RepositoryStatus,
    SetupResult,
    SetupSpec,
    WorktreeCreateError,
    add_worktree,
    delete_branch,
    initialize_worktree,
    remove_worktree,
    repository_status,
    unused_branch_name,
)

from app.database.dto import ChatDTO, ChatWorktreeDTO
from app.services.agent.session_access_service import access_roots_from_json
from app.services.chat.chat_service import ChatService
from app.services.chat.chat_todo_sync import chat_list_folder, seed_todos_in_workspace
from app.services.chat.effective_workspace import resolve_effective_chat_workspace

from .guard import is_own_status
from .hold import hold_chat_folders
from .lock import chat_lock
from .paths import first_of_each_path, is_session_worktree_path, is_within, preferred_branch, remap, worktree_path_for
from .settings import load_setup, to_spec
from .store import add_record, delete_record, list_records, repoint_chat
from .types import (
    IsolationResult,
    SessionWorktreeError,
    SessionWorktreeFailure,
    SkippedRoot,
    SkipReason,
)

logger = logging.getLogger(__name__)

# How long git may take to check a repository out: a large one needs far more than the default of a small one.
_CHECKOUT_SECONDS = 600.0
_MESSAGE_CHARS = 300


@dataclass(frozen=True, slots=True)
class _Seed:
    """One repository to give the chat a copy of. ``replaces`` is the folder the chat's paths lie in now: the repository
    itself, or, for a fork, the copy the parent chat works in."""

    source_root: str
    replaces: str
    start_point: str
    base_commit: str
    base_branch: str | None
    workspace_subpath: str | None
    previous_workspace_dir: str | None


async def _load_chat(chat_id: str) -> ChatDTO:
    chat = await ChatService.get_chat_metadata(chat_id)
    if chat is None:
        raise SessionWorktreeError(SessionWorktreeFailure.CHAT_NOT_FOUND)
    if chat.is_incognito:
        raise SessionWorktreeError(SessionWorktreeFailure.INCOGNITO_CHAT)
    return chat


async def _status(folder: str) -> tuple[RepositoryStatus, str] | SkippedRoot:
    """The repository ``folder`` is in and its last commit, or why it cannot be given a copy."""
    try:
        status = await repository_status(folder)
    except OSError as exc:  # git cannot be run safely here, or ran out of time
        return SkippedRoot(folder, SkipReason.CREATE_FAILED, str(exc)[:_MESSAGE_CHARS])
    if status is None:
        return SkippedRoot(folder, SkipReason.NOT_A_REPOSITORY)
    if status.head is None:
        return SkippedRoot(folder, SkipReason.NO_COMMITS)
    return status, status.head


async def _seeds_from_folders(
    chat: ChatDTO, workspace: str | None, existing: Sequence[ChatWorktreeDTO]
) -> tuple[list[_Seed], list[SkippedRoot], dict[str, int]]:
    """A seed for every repository the chat works in that has no copy yet: its working directory first, then the extra
    folders it may write to."""
    folders = [workspace] if workspace and not is_session_worktree_path(workspace) else []
    folders += [
        root.path
        for root in access_roots_from_json(chat.session_access_roots)
        if root.writable and not is_session_worktree_path(root.path)
    ]
    known = {record.source_root for record in existing}
    seeds: dict[str, _Seed] = {}
    skipped: list[SkippedRoot] = []
    uncommitted: dict[str, int] = {}
    for folder in dict.fromkeys(folders):
        found = await _status(folder)
        if isinstance(found, SkippedRoot):
            skipped.append(found)
            continue
        status, head = found
        if status.root in known or status.root in seeds:
            continue
        holds_workspace = folder == workspace
        seeds[status.root] = _Seed(
            source_root=status.root,
            replaces=status.root,
            start_point=head,
            base_commit=head,
            base_branch=status.branch,
            workspace_subpath=_subpath(folder, status.root) if holds_workspace else None,
            previous_workspace_dir=chat.workspace_dir if holds_workspace else None,
        )
        uncommitted[status.root] = len(status.files)
    return list(seeds.values()), skipped, uncommitted


def _subpath(folder: str, root: str) -> str:
    relative = os.path.relpath(os.path.realpath(folder), root)
    return "" if relative == "." else relative


async def _seeds_from_parent(
    parent: Sequence[ChatWorktreeDTO],
) -> tuple[list[_Seed], list[SkippedRoot], dict[str, int]]:
    """A seed for each copy of a parent chat: the child starts from what the parent has committed in it."""
    seeds: list[_Seed] = []
    skipped: list[SkippedRoot] = []
    uncommitted: dict[str, int] = {}
    for record in parent:
        try:
            status = await repository_status(record.path)
        except OSError:
            status = None
        if status is None or status.head is None or not is_own_status(status, record.path):
            skipped.append(SkippedRoot(record.source_root, SkipReason.CREATE_FAILED, "The copy it is forked from cannot be read"))
            continue
        seeds.append(
            _Seed(
                source_root=record.source_root,
                replaces=record.path,
                start_point=status.head,
                base_commit=record.base_commit,
                base_branch=record.base_branch,
                workspace_subpath=record.workspace_subpath,
                previous_workspace_dir=record.previous_workspace_dir,
            )
        )
        uncommitted[record.source_root] = len(status.files)
    return seeds, skipped, uncommitted


def _used_by(chat: ChatDTO, workspace: str | None, copies: Sequence[ChatWorktreeDTO]) -> list[ChatWorktreeDTO]:
    """The copies a fork's own folders lie in. A fork does not inherit its parent's extra folders, so a copy of one of
    those would be a directory nothing works in."""
    folders = [workspace] if workspace else []
    folders += [root.path for root in access_roots_from_json(chat.session_access_roots) if root.writable]
    return [copy for copy in copies if any(is_within(folder, copy.path) for folder in folders)]


async def _discard_failed(record: ChatWorktreeDTO) -> None:
    """Take back what a failed creation left: the registration in the repository, the directory and the new branch."""
    await remove_worktree(record.source_root, record.path, context="session")
    if is_session_worktree_path(record.path):
        await asyncio.to_thread(shutil.rmtree, record.path, True)
    await delete_branch(record.source_root, record.branch, merged_only=True)


async def _prepare(record: ChatWorktreeDTO, spec: SetupSpec) -> SetupResult:
    """Copy, link and run the user's command. A copy works without them, so a failure here is reported, not raised."""
    try:
        return await initialize_worktree(record.source_root, record.path, spec)
    except Exception:
        logger.warning("Preparing the session worktree %s failed", record.path, exc_info=True)
        return SetupResult(copied=(), linked=(), skipped=(), command_ok=None, output_tail="")


async def _cut(chat_id: str, seed: _Seed, spec: SetupSpec) -> tuple[ChatWorktreeDTO, SetupResult] | SkippedRoot:
    try:
        branch = await unused_branch_name(seed.source_root, preferred_branch(chat_id))
        path = worktree_path_for(chat_id, seed.source_root)
    except (ValueError, OSError) as exc:
        return SkippedRoot(seed.source_root, SkipReason.CREATE_FAILED, str(exc)[:_MESSAGE_CHARS])
    record = ChatWorktreeDTO(
        id=str(uuid.uuid4()),
        chat_id=chat_id,
        source_root=seed.source_root,
        path=str(path),
        branch=branch,
        base_branch=seed.base_branch,
        base_commit=seed.base_commit,
        workspace_subpath=seed.workspace_subpath,
        previous_workspace_dir=seed.previous_workspace_dir,
    )
    await add_record(record)
    made = await add_worktree(
        seed.source_root,
        branch,
        str(path),
        context="session",
        start_point=seed.start_point,
        timeout=_CHECKOUT_SECONDS,
    )
    if isinstance(made, WorktreeCreateError):
        await _discard_failed(record)
        await delete_record(record.id)
        return SkippedRoot(seed.source_root, SkipReason.CREATE_FAILED, made.message or made.reason.value)
    return record, await _prepare(record, spec)


def _moved_folder(folder: str, old_root: str, record: ChatWorktreeDTO) -> str | None:
    """Where ``folder`` is in the copy; the copy's root when the copy does not hold that subfolder (git does not track an
    empty or ignored one)."""
    moved = remap(folder, old_root, record.path) if os.path.isabs(folder) else None
    if moved is None:
        return None
    return moved if os.path.isdir(moved) else record.path


def _repointing(
    workspace: str | None, planned_dir: str | None, moves: Sequence[tuple[str, ChatWorktreeDTO]]
) -> Callable[[ChatDTO], dict[str, object]]:
    """The chat's updates that point its working directory and access roots into the copies. The working directory is
    left alone when the chat's own field is no longer what the run planned with: somebody changed it meanwhile."""

    def edit(chat: ChatDTO) -> dict[str, object]:
        updates: dict[str, object] = {}
        if workspace is not None and chat.workspace_dir == planned_dir:
            for old_root, record in moves:
                if (moved := _moved_folder(workspace, old_root, record)) is not None:
                    updates["workspace_dir"] = moved
                    break
        roots = [dict(root) for root in chat.session_access_roots or []]
        for root in roots:
            for old_root, record in moves:
                if (moved := _moved_folder(str(root.get("path", "")), old_root, record)) is not None:
                    root["path"] = moved
                    break
        if (kept := first_of_each_path(roots)) != list(chat.session_access_roots or []):
            updates["session_access_roots"] = kept
        return updates

    return edit


async def isolate_chat(
    chat_id: str, *, with_command: bool, inherit: Sequence[ChatWorktreeDTO] = (), realign: bool = True
) -> IsolationResult:
    """Give ``chat_id`` a copy of every repository it works in and point its folders at the copies.

    ``inherit`` is for a fork: the copies of the parent chat, from whose committed state the child gets a copy of each one
    its own folders lie in.
    ``with_command`` says whether the user's setup command may run for the new copies.
    ``realign`` says whether the chat's list follows the folder it moves to; a fork writes its list itself, once its copies
    are cut, so it passes False.
    """
    async with chat_lock(chat_id), hold_chat_folders(chat_id):
        chat = await _load_chat(chat_id)
        existing = await list_records(chat_id)
        workspace = await resolve_effective_chat_workspace(chat, jit_fallback=False)
        list_folder = await chat_list_folder(chat_id)
        if inherit:
            seeds, skipped, uncommitted = await _seeds_from_parent(_used_by(chat, workspace, inherit))
        else:
            seeds, skipped, uncommitted = await _seeds_from_folders(chat, workspace, existing)
        spec = to_spec(await load_setup(), with_command=with_command)
        created: list[ChatWorktreeDTO] = []
        setup: dict[str, SetupResult] = {}
        # A copy whose directory is gone is never somewhere to point the chat at: the panel offers its removal instead.
        moves: list[tuple[str, ChatWorktreeDTO]] = [
            (record.source_root, record) for record in existing if await asyncio.to_thread(os.path.isdir, record.path)
        ]
        for seed in seeds:
            cut = await _cut(chat_id, seed, spec)
            if isinstance(cut, SkippedRoot):
                skipped.append(cut)
                uncommitted.pop(seed.source_root, None)
                continue
            record, result = cut
            created.append(record)
            setup[record.id] = result
            moves.append((seed.replaces, record))
        if moves:
            await repoint_chat(chat_id, _repointing(workspace, chat.workspace_dir, moves))
            # Inside the hold: no turn can start until it is released, so the list written here cannot race one.
            if realign and await chat_list_folder(chat_id) != list_folder:
                await seed_todos_in_workspace(chat_id, caller_holds_chat=True)
        return IsolationResult(
            worktrees=(*existing, *created),
            created=tuple(record.id for record in created),
            skipped=tuple(skipped),
            uncommitted_in_source=uncommitted,
            setup=setup,
        )
