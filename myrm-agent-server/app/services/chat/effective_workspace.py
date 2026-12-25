"""[INPUT]
- app.database.dto::ChatDTO (POS: chat metadata transfer object)
- app.services.project.project_service::ProjectService (POS: project CRUD)
- app.services.agent.params.workspace_resolve::resolve_default_chat_workspace_dir (POS: JIT sandbox bind)
- app.services.agent.params.workspace_resolve::default_chat_workspace_path (POS: pure JIT sandbox path)
- app.platform_utils.workspace_root::get_workspace_root (POS: process workspace root)
- app.services.workspace.workspace_path_policy::is_workspace_root_grantable (POS: stored workspace still safe to grant)
- app.services.workspace.session_worktree.paths::is_session_worktree_path (POS: whether a folder is one of the chat's own isolated copies)

[OUTPUT]
- resolve_effective_chat_workspace: SSOT workspace path for Agent + UI
- find_chat_workspace_root: workspace root of a chat, None when it has none (callers that must not fall back)
- resolve_chat_workspace_root: SSOT workspace root the runs of a chat wrote to (vault, artifacts, snapshots)

[POS]
Single resolution order for chat workspace directories: the chat's own isolated copy, then project bind path,
then chat.workspace_dir, then optional JIT chat_{id} sandbox. The isolated copy comes first because it is the
chat's answer to the project folder it was cut from: a project-bound chat would otherwise never work in it. A stored
path that is or contains a protected root (home, ``/``) is skipped whenever it is read, so a persisted value never
hands the sandbox write access to it, whatever wrote it. The checks that read the file system run on a worker thread,
because the callers are request handlers whose event loop serves every other chat.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from app.database.dto import ChatDTO
from app.services.workspace.session_worktree.paths import is_session_worktree_path
from app.services.workspace.workspace_path_policy import is_workspace_root_grantable

logger = logging.getLogger(__name__)


def _grantable_workspace(path: str, *, owner: str) -> str | None:
    """``path`` when it may be granted as a workspace, None (with a warning) when it contains protected locations."""
    if is_workspace_root_grantable(path):
        return path
    logger.warning("Ignoring the %s workspace %r: it contains protected locations and is too broad", owner, path)
    return None


def _isolated_copy(path: str) -> str | None:
    """``path`` when it is one of the chat's own isolated copies and may still be granted."""
    if is_session_worktree_path(path):
        return _grantable_workspace(path, owner="chat")
    return None


async def resolve_effective_chat_workspace(
    chat: ChatDTO,
    *,
    jit_fallback: bool = True,
    persist_jit: bool = False,
) -> str | None:
    """Resolve the workspace directory Agent and UI should use for a chat."""
    workspace_dir = chat.workspace_dir
    if workspace_dir and (isolated := await asyncio.to_thread(_isolated_copy, workspace_dir)):
        return isolated

    project_id = getattr(chat, "project_id", None)
    if project_id:
        from app.services.project.project_service import ProjectService

        project = await ProjectService.get_project(project_id)
        if (
            project
            and project.workspace_path
            and (bound := await asyncio.to_thread(_grantable_workspace, project.workspace_path, owner="project"))
        ):
            return bound

    if workspace_dir and (chat_dir := await asyncio.to_thread(_grantable_workspace, workspace_dir, owner="chat")):
        return chat_dir

    if not jit_fallback:
        return None

    from app.services.agent.params.workspace_resolve import (
        resolve_default_chat_workspace_dir,
    )

    return await resolve_default_chat_workspace_dir(
        chat.id,
        persist_workspace=persist_jit,
    )


async def find_chat_workspace_root(chat_id: str, *, include_trashed: bool = False) -> Path | None:
    """Workspace root the runs of ``chat_id`` work in, or None when the chat has no workspace to speak of.

    Read-only: unlike ``resolve_effective_chat_workspace(jit_fallback=True)`` it never creates a
    sandbox directory. A chat without a bound workspace answers with the pure JIT path its first run
    would create, so what lives there stays reachable. None means the id cannot name a workspace
    directory at all (path separators, ``..``) and the chat has none bound. ``include_trashed`` lets
    a trashed chat answer too, so the folder it would return to on restore stays known.
    """
    from app.services.agent.params.workspace_resolve import default_chat_workspace_path
    from app.services.chat.chat_service import ChatService

    chat = await ChatService.get_chat_metadata(chat_id, include_trashed=include_trashed)
    if chat is not None and (bound := await resolve_effective_chat_workspace(chat, jit_fallback=False)):
        return Path(bound)
    try:
        return default_chat_workspace_path(chat_id)
    except ValueError:
        return None


async def resolve_chat_workspace_root(chat_id: str | None) -> Path:
    """Workspace root the runs of ``chat_id`` wrote their vault objects and artifacts to.

    Without a chat id (artifacts that belong to no chat) or when the chat has no workspace the answer
    is the run-bound or process workspace root.
    """
    from app.platform_utils.workspace_root import get_workspace_root

    if chat_id and chat_id.strip() and (found := await find_chat_workspace_root(chat_id.strip())) is not None:
        return found
    return get_workspace_root()
