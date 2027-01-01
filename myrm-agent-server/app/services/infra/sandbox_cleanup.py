"""Workspace cleanup for deleted chats: each chat's sandbox folder and the artifact vault objects it wrote.

[INPUT]
- myrm_agent_harness.toolkits.code_execution::create_workspace_service (POS: finds a sandbox by its session id and deletes it)
- myrm_agent_harness.toolkits.code_execution.security::validate_path_component (POS: rejects a session id that is not one folder name)
- myrm_agent_harness.agent.artifacts.vault::ArtifactVault (POS: the artifact vault of a sandbox and of the harness directory)
- app.config.settings::settings (POS: the harness directory every sandbox lives under)
- app.database.repositories.chat_repo::ChatRepository (POS: the folders the chats, trashed ones included, work in or hold)
- app.database.repositories.chat_worktree_repo::ChatWorktreeRepository (POS: the repositories the copies still cut from)
- app.database.repositories.uow::UnitOfWork (POS: the read session those checks run in)
- app.services.agent.params.workspace_resolve::chat_session_id (POS: the session id, and so the folder name, of a chat's sandbox)
- app.services.infra.kept_sandboxes (POS: the registry of sandboxes kept while a chat or a copy depends on them)

[OUTPUT]
- WorkspaceCleanupService: cleans the sandboxes and vault objects of one or several chats
- cleanup_chat_workspace, cleanup_chat_workspaces: module-level wrappers of the above
- reclaim_unused_sandboxes: removes the kept sandboxes that nothing depends on any more

[POS]
A sandbox another chat still works in is not removed, and neither is one that shares files with the repository of a copy: the
copy commits into that repository and the chat's uncommitted files in the sandbox are not carried into the copy. A fork shares
its parent's sandbox until it is isolated, so deleting the parent for good keeps the folder, vault included, until nothing
depends on it any more. Several chats are cleaned in one call so the shared vault is scanned once, not once per chat.
"""

import asyncio
import logging
import os
import re
import shutil
from collections.abc import Iterable, Sequence
from pathlib import Path

from myrm_agent_harness.toolkits.code_execution import create_workspace_service
from myrm_agent_harness.toolkits.code_execution.security import validate_path_component

from app.config.settings import settings
from app.database.repositories.chat_repo import ChatRepository
from app.database.repositories.chat_worktree_repo import ChatWorktreeRepository
from app.database.repositories.uow import UnitOfWork
from app.services.agent.params.workspace_resolve import chat_session_id
from app.services.infra import kept_sandboxes

logger = logging.getLogger(__name__)
_PATH_SEPARATORS = re.compile(r"[\\/]+")


def _purge_vault_objects(harness_dir: Path, chat_ids: Sequence[str], kept: frozenset[str]) -> int:
    """Delete the vault objects of ``chat_ids`` and return how many went.

    A kept sandbox still holds the files of the chats that work in it, vault included, so its vault stays until its folder
    is removed. Walks and unlinks files, so it blocks; callers run it in a worker thread.
    """
    from myrm_agent_harness.agent.artifacts.vault import ArtifactVault

    purged_total = 0
    for chat_id in chat_ids:
        session_id = chat_session_id(chat_id)
        session_workspace = harness_dir / "workspaces" / session_id
        if session_id not in kept and session_workspace.exists():
            purged_total += ArtifactVault(str(session_workspace)).purge_all()

    # The shared root holds task-tagged objects of every chat; the whole batch is scanned once.
    purged_total += ArtifactVault(str(harness_dir)).purge_by_task_ids(chat_ids)
    return purged_total


def _remove_unregistered_sandbox(directory: Path) -> bool:
    """Remove a sandbox directory no run has registered yet; True when nothing of it is left.

    A long pasted message is saved into its chat's sandbox before the chat's first run: the directory
    exists without the metadata the workspace service finds a sandbox by.
    """
    if not directory.is_dir():
        return True
    shutil.rmtree(directory, ignore_errors=True)
    return not directory.exists()


async def _delete_sandbox(session_id: str) -> bool:
    """Delete the sandbox folder ``session_id`` with everything in it; True when no trace of it is left.

    Fail-open: a failure is logged and reported as False, so the folder stays registered for a later attempt.
    """
    if not validate_path_component(session_id, "chat workspace id").is_safe:
        return True
    try:
        workspace_service = create_workspace_service(root_dir=Path(settings.database.harness_dir))
        directory = workspace_service.workspaces_root / session_id
        workspace = await workspace_service.find_by_session_id(session_id)
        if workspace:
            await workspace_service.delete(workspace)
            logger.info("Cleaned workspace: %s", workspace.id)
        else:
            await asyncio.to_thread(_remove_unregistered_sandbox, directory)
        return not directory.exists()
    except Exception as e:
        logger.error("Failed to cleanup storage workspace (session=%s): %s", session_id, e)
        return False


def _path_components(paths: Iterable[str]) -> set[str]:
    """Every name a stored path runs through: a folder is in a sandbox when a path of it passes through the sandbox."""
    return {part for path in paths for part in _PATH_SEPARATORS.split(path) if part}


def _share_files(sandbox: str, source: str) -> bool:
    """Whether one of two real paths lies inside the other, so that each can hold files of the other."""
    left, right = os.path.normcase(sandbox), os.path.normcase(source)
    try:
        shared = os.path.commonpath([left, right])
    except ValueError:  # Windows paths on different drives share no folder at all
        return False
    return shared in (left, right)


async def _sandboxes_in_use(session_ids: Sequence[str]) -> set[str]:
    """The sandboxes among ``session_ids`` that a chat still works in, or a copy still depends on.

    A chat works in a sandbox when its working folder or one of its extra folders passes through it, trashed chats included.
    A copy depends on every sandbox its repository shares files with: the copy commits into that repository, and the files
    the chat left uncommitted in the sandbox are not carried into the copy. A copy counts until its row is gone, which
    happens only after its directory and branch are removed, so a copy whose teardown failed keeps its repository in place
    for the next attempt.
    """
    async with UnitOfWork() as uow:
        session = uow.session
        assert session is not None
        folders = await ChatRepository.folder_paths(session)
        sources = await ChatWorktreeRepository.source_roots(session)
    named = _path_components(folders)
    workspaces = os.path.realpath(Path(settings.database.harness_dir) / "workspaces")
    real_sources = [os.path.realpath(source) for source in sources]
    in_use: set[str] = set()
    for session_id in session_ids:
        sandbox = os.path.realpath(os.path.join(workspaces, session_id))
        if session_id in named or any(_share_files(sandbox, source) for source in real_sources):
            in_use.add(session_id)
    return in_use


async def _keep_sandboxes_in_use(chat_ids: Sequence[str]) -> frozenset[str]:
    """Register the sandboxes of ``chat_ids`` that a chat or a copy still depends on; returns their session ids.

    A fork works in its parent's sandbox until it is isolated, so deleting the parent for good must not take the folder from
    under the fork. The folder stays registered until nothing depends on it any more (``reclaim_unused_sandboxes``).
    """
    in_use = await _sandboxes_in_use([chat_session_id(chat_id) for chat_id in chat_ids])
    if in_use:
        await asyncio.to_thread(kept_sandboxes.keep, in_use)
    return frozenset(in_use)


class WorkspaceCleanupService:
    """Workspace cleanup service."""

    @staticmethod
    async def cleanup_chat_workspace(chat_id: str) -> dict[str, bool]:
        """Clean up workspace resources associated with a chat.

        Args:
            chat_id: Chat ID.

        Returns:
            Cleanup result dict with per-resource status.
        """
        return await WorkspaceCleanupService.cleanup_chat_workspaces([chat_id])

    @staticmethod
    async def cleanup_chat_workspaces(chat_ids: Sequence[str]) -> dict[str, bool]:
        """Clean up the workspace resources of several chats, scanning the shared vault once.

        A sandbox another chat still works in is kept and counts as cleaned: it is removed with its last chat.

        Args:
            chat_ids: Chat IDs.

        Returns:
            Cleanup result dict with per-resource status; a resource is True only if it succeeded for every chat.
        """
        if not chat_ids:
            return {"storage_workspace": True, "artifact_vault": True}
        try:
            kept = await _keep_sandboxes_in_use(chat_ids)
        except Exception as e:
            # Without the answer any of these folders may be the one another chat works in, so none is touched.
            logger.error("Failed to check the sandboxes of %d chats for other chats, keeping all: %s", len(chat_ids), e)
            return {"storage_workspace": False, "artifact_vault": False}
        storage_cleaned = True
        for chat_id in chat_ids:
            session_id = chat_session_id(chat_id)
            if session_id not in kept:
                storage_cleaned = await _delete_sandbox(session_id) and storage_cleaned
        return {
            "storage_workspace": storage_cleaned,
            "artifact_vault": await WorkspaceCleanupService._cleanup_artifact_vault(chat_ids, kept),
        }

    @staticmethod
    async def _cleanup_artifact_vault(chat_ids: Sequence[str], kept: frozenset[str]) -> bool:
        """Clean up oversized temporary objects produced in ArtifactVault for these chats."""
        try:
            purged_total = await asyncio.to_thread(_purge_vault_objects, Path(settings.database.harness_dir), chat_ids, kept)
            if purged_total > 0:
                logger.info("Cleaned %d vault artifacts (chats=%d)", purged_total, len(chat_ids))
            return True
        except Exception as e:
            logger.warning("Failed to cleanup artifact vault for %d chats: %s", len(chat_ids), e)
            return False


async def reclaim_unused_sandboxes() -> None:
    """Remove the kept sandboxes that nothing depends on any more: no chat works in them and no copy shares files with them.

    The last chat or copy that depended on a kept sandbox frees it by being deleted for good, and the startup sweep frees the
    ones of copies it disposes. Fail-open like every teardown step: a sandbox that cannot be checked or removed stays
    registered for the next call.
    """
    try:
        kept = await asyncio.to_thread(kept_sandboxes.kept_names)
        if not kept:
            return
        in_use = await _sandboxes_in_use(sorted(kept))
        for session_id in sorted(kept - in_use):
            if await _delete_sandbox(session_id):
                await asyncio.to_thread(kept_sandboxes.release, [session_id])
                logger.info("Reclaimed kept sandbox %s: no chat works in it any more", session_id)
    except Exception as e:
        logger.warning("Failed to reclaim the kept sandboxes: %s", e)


async def cleanup_chat_workspace(chat_id: str) -> dict[str, bool]:
    """Convenience function for chat workspace cleanup."""
    return await WorkspaceCleanupService.cleanup_chat_workspace(chat_id)


async def cleanup_chat_workspaces(chat_ids: Sequence[str]) -> dict[str, bool]:
    """Convenience function for cleaning the workspaces of several chats at once."""
    return await WorkspaceCleanupService.cleanup_chat_workspaces(chat_ids)
