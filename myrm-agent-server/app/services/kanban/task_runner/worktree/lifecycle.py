"""Git worktree lifecycle orchestration for KanbanTaskRunner.

[INPUT]
- myrm_agent_harness.api::KanbanStore (POS: Public protocol re-exports; KanbanStore defined in toolkits.kanban.protocols.)
- myrm_agent_harness.toolkits.kanban.types (POS: Kanban domain types.)
- myrm_agent_harness.api.git_workspace (POS: 经加固 git argv 的 worktree add/分支删除/auto-commit/merge、per-repository merge 锁、分支名校验与 WorktreeCreateError)
- worktree.merge (POS: merge 前置 git 步骤——可合并判断/target 分支切换/分支名校验)
- worktree.cleanup (POS: safe/force 清理)
- app.services.kanban.worktree_landing::wait_parents_landed (POS: 等待进行中的父任务 merge 落地)

[OUTPUT]
- resolve_base_dir, resolve_workspace, create_worktree, merge_task_worktree
- worktree_dir, _sanitize_git_branch, _worktree_branch_name (分支名消毒/唯一化，测试直接引用)

[POS]
Git worktree 生命周期编排：resolve workspace path、创建 per-task worktree，
以及把完成的 task worktree merge 回目标分支。git 命令全部委托 harness 的 git_workspace 工具集；
本模块只决定目录、分支命名与 task 语义。
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from myrm_agent_harness.api import KanbanStore
from myrm_agent_harness.api.git_workspace import (
    GitIdentity,
    WorktreeCreateError,
    add_worktree,
    commit_if_dirty,
    commits_ahead,
    delete_branch,
    is_valid_branch_name,
    merge_branch,
    merge_lock,
)
from myrm_agent_harness.toolkits.kanban.types import KanbanTask, TaskEventKind

from app.services.kanban.task_runner.worktree.cleanup import cleanup_worktree
from app.services.kanban.task_runner.worktree.merge import _ensure_target_branch_checked_out
from app.services.kanban.worktree_landing import wait_parents_landed

logger = logging.getLogger(__name__)

WORKTREE_DIR_NAME = ".worktrees"

# The author of the auto-commit and the merge commit in a repository that has none configured.
_AGENT_IDENTITY = GitIdentity(name="Myrm Agent", email="agent@myrm.local")


def _sanitize_git_branch(name: str) -> str:
    """Normalize an arbitrary string into a valid git branch name.

    Git forbids spaces, `~ ^ : ? * [ \\`, control chars, leading/trailing
    slashes, `..`, and names starting with `-`.  Replace illegal sequences
    with `-` instead of rejecting them so user-supplied branches degrade
    gracefully instead of failing the whole worktree creation.
    """
    cleaned = name.strip().replace("/", "-").replace("\\", "-")
    cleaned = re.sub(r"[~\^:?*\[\]]", "-", cleaned)
    cleaned = re.sub(r"\.\.+", "-", cleaned)
    cleaned = re.sub(r"\s+", "-", cleaned)
    cleaned = re.sub(r"-{2,}", "-", cleaned)
    cleaned = cleaned.strip("-")
    return cleaned or "worktree"


def _worktree_branch_name(branch: str, task_id: str) -> str:
    """Unique per-task worktree branch derived from the user-facing branch.

    Two tasks may share the same target ``branch`` (e.g. the repo's current
    branch is the default for every task).  A unique suffix guarantees each
    task's worktree never collides with a sibling task's worktree, so
    ``git worktree add --force -B`` only ever force-updates its own branch
    instead of silently resetting another task's commits.
    """
    return f"{_sanitize_git_branch(branch)}-{task_id[:8]}"


async def resolve_base_dir(store: KanbanStore, task: KanbanTask) -> str | None:
    if task.workspace_path:
        return task.workspace_path
    if not task.board_id:
        return None
    board = await store.get_board(task.board_id)
    if board and board.settings and board.settings.default_workdir:
        return board.settings.default_workdir
    return None


def worktree_dir(base_dir: str, branch: str, task_id: str) -> str:
    safe_name = branch.replace("/", "-").replace("\\", "-")
    return os.path.join(base_dir, WORKTREE_DIR_NAME, f"{safe_name}-{task_id[:8]}")


async def create_worktree(base_dir: str, branch: str, task_id: str) -> str | WorktreeCreateError:
    """Create a per-task worktree. Returns path on success or structured error."""
    worktree_path = worktree_dir(base_dir, branch, task_id)
    unique_branch = _worktree_branch_name(branch, task_id)

    if Path(worktree_path).exists():
        logger.info("Worktree already exists at %s for task %s", worktree_path, task_id[:8])
        return worktree_path

    return await add_worktree(
        base_dir,
        unique_branch,
        worktree_path,
        context="kanban task",
        exclude_dir_name=WORKTREE_DIR_NAME,
    )


async def resolve_workspace(store: KanbanStore, task: KanbanTask) -> str | None:
    base_dir = await resolve_base_dir(store, task)
    if not base_dir:
        return None

    # A worktree is cut from the repository as it is now, so parents whose merge is still in flight must land first;
    # a task without a branch works in base_dir itself, which those merges are writing to.
    await wait_parents_landed(store, task)

    if not task.branch:
        return base_dir

    worktree_path = worktree_dir(base_dir, task.branch, task.task_id)
    created = not Path(worktree_path).exists()
    result = await create_worktree(base_dir, task.branch, task.task_id)
    if isinstance(result, str):
        if created:
            await store.append_event(
                task.task_id,
                TaskEventKind.BRANCH_SWITCHED,
                payload={"branch": task.branch, "worktree_path": result},
            )
        return result

    logger.warning(
        "Worktree creation failed for task %s (reason=%s), falling back to base_dir",
        task.task_id[:8],
        result.reason.value,
    )
    return base_dir


async def merge_task_worktree(store: KanbanStore, task: KanbanTask) -> tuple[bool, list[str]]:
    """Merge a completed task's worktree commits back into its target branch.

    Returns (success, conflict_files).  On success ``conflict_files`` is empty;
    on conflict the worktree and its unique branch are preserved so the
    operator can resolve manually — commits are never silently dropped — and
    the merge is rolled back so later merges on the same repo are not blocked.
    Merges on the same base_dir are serialized to avoid racing on git's shared
    index.
    """
    if not task.branch:
        return True, []

    base_dir = await resolve_base_dir(store, task)
    if not base_dir:
        return True, []

    async with merge_lock(base_dir):
        return await _merge_task_worktree_locked(store, task, base_dir, task.branch)


async def _merge_task_worktree_locked(
    store: KanbanStore,
    task: KanbanTask,
    base_dir: str,
    branch: str,
) -> tuple[bool, list[str]]:
    path = worktree_dir(base_dir, branch, task.task_id)
    if not Path(path).exists():
        return True, []

    # Reject unusable branch names before any git command runs; a leading ``-``
    # or git-forbidden characters would otherwise be parsed as CLI options.
    if not is_valid_branch_name(branch):
        logger.warning(
            "Unusable target branch %r for task %s; merge skipped, worktree preserved",
            branch,
            task.task_id[:8],
        )
        return False, []

    unique_branch = _worktree_branch_name(branch, task.task_id)

    # Auto-commit uncommitted worktree changes so agent edits made with
    # file tools (not git commits) still land in the merge.  If the commit
    # fails the worktree is preserved — cleaning it up would drop those edits.
    if not await commit_if_dirty(path, message=f"Auto-commit kanban task {task.task_id[:8]}", identity=_AGENT_IDENTITY):
        logger.warning(
            "Cannot commit dirty worktree %s for task %s; merge skipped, worktree preserved for manual handling",
            path,
            task.task_id[:8],
        )
        return False, []
    # ``None`` (git could not count) never skips the merge: only a count of zero proves there is nothing to land.
    if await commits_ahead(base_dir, unique_branch, branch) == 0:
        logger.info(
            "No commits on branch %s for task %s; skipping merge",
            unique_branch,
            task.task_id[:8],
        )
        await cleanup_worktree(store, task, force=True)
        await delete_branch(base_dir, unique_branch)
        return True, []

    # Ensure the merge lands on the task's target branch, not whatever is
    # currently checked out.  Default tasks share the current branch so this
    # is usually a no-op, but an explicit target branch must be honored.
    if not await _ensure_target_branch_checked_out(base_dir, branch):
        logger.warning(
            "Cannot switch to target branch %s for task %s; merge skipped",
            branch,
            task.task_id[:8],
        )
        return False, []

    outcome = await merge_branch(base_dir, unique_branch, f"Merge kanban task {task.task_id[:8]}", identity=_AGENT_IDENTITY)
    if not outcome.merged:
        # The worktree and its unique branch are preserved, so no commit is
        # lost; only the failed merge is rolled back by the shared helper.
        logger.warning(
            "Merge of task %s branch %s into %s failed (conflicts=%d): %s",
            task.task_id[:8],
            unique_branch,
            branch,
            len(outcome.conflicts),
            outcome.stderr[:300],
        )
        return False, outcome.conflicts
    logger.info(
        "Merged task %s branch %s into %s",
        task.task_id[:8],
        unique_branch,
        branch,
    )
    await cleanup_worktree(store, task, force=True)
    await delete_branch(base_dir, unique_branch)
    return True, []
