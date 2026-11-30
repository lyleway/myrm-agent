"""Worktree cleanup and branch deletion helpers for KanbanTaskRunner.

[INPUT]
- myrm_agent_harness.api::KanbanStore (POS: Public protocol re-exports)
- myrm_agent_harness.toolkits.kanban.types::KanbanTask (POS: Kanban domain types)
- worktree.lifecycle (POS: worktree_dir / resolve_repos)
- myrm_agent_harness.api.git_workspace (POS: remove_worktree / worktree_is_dirty, the latter fail-closed)

[OUTPUT]
- cleanup_repo_worktree (bool: 一个仓库里的 worktree 是否已移除)
- cleanup_worktree (bool: 任务在所有仓库里的 worktree 是否都已移除)

[POS]
Worktree 生命周期清理：safe 模式下检测未提交改动并保留 dirty worktree，避免
数据丢失；force 模式（merge 成功后）无条件删除。git 命令委托 harness 的 git_workspace 工具集。
一个仓库的清理只动那个仓库的 worktree：横跨多个仓库的任务在某个仓库 merge 成功后，
其余仓库里尚未 merge 的 worktree 必须原封不动。
"""

from __future__ import annotations

import logging
from pathlib import Path

from myrm_agent_harness.api import KanbanStore
from myrm_agent_harness.api.git_workspace import remove_worktree, worktree_is_dirty
from myrm_agent_harness.toolkits.kanban.types import KanbanTask

logger = logging.getLogger(__name__)


async def cleanup_repo_worktree(base_dir: str, path: str, task_id: str, *, force: bool = False) -> bool:
    """Remove the worktree of a task at ``path`` in the repository ``base_dir``, preserving uncommitted agent edits.

    ``force=True`` (used after a successful merge) deletes unconditionally —
    the worktree was auto-committed and merged, so nothing is lost.  The
    default safe mode checks for uncommitted changes first and keeps the
    worktree when it is dirty, so an ARCHIVED/FAILED task never silently
    drops file-tool edits the agent never committed.  Returns True when the
    worktree was removed (or absent); False when preserved due to dirtiness.
    """
    if not Path(path).exists():
        return True

    if not force and await worktree_is_dirty(path):
        logger.warning(
            "Worktree %s for task %s has uncommitted changes; preserved for "
            "manual handling instead of deleting (would lose data)",
            path,
            task_id[:8],
        )
        return False

    return await remove_worktree(base_dir, path, context=f"kanban task {task_id[:8]}")


async def cleanup_worktree(store: KanbanStore, task: KanbanTask, *, force: bool = False) -> bool:
    """Remove the worktrees of a task in every repository it works in (see ``cleanup_repo_worktree``).

    Every repository is handled even when one keeps its worktree; True only when none was preserved.
    """
    from app.services.kanban.task_runner.worktree.lifecycle import resolve_repos, worktree_dir

    if not task.branch:
        return True

    removed = [
        await cleanup_repo_worktree(repo, worktree_dir(repo, task.branch, task.task_id), task.task_id, force=force)
        for repo in await resolve_repos(store, task)
    ]
    return all(removed)
