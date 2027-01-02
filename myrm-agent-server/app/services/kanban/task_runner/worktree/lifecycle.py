"""Git worktree lifecycle orchestration for KanbanTaskRunner.

[INPUT]
- myrm_agent_harness.api::KanbanStore (POS: Public protocol re-exports; KanbanStore defined in toolkits.kanban.protocols.)
- myrm_agent_harness.toolkits.kanban.types (POS: Kanban domain types.)
- myrm_agent_harness.api.git_workspace (POS: 经加固 git argv 的 worktree add/分支删除/auto-commit/merge、per-repository merge 锁、分支名校验与 WorktreeCreateError)
- worktree.merge (POS: merge 前置 git 步骤——可合并判断/target 分支切换/分支名校验)
- worktree.cleanup (POS: safe/force 清理)
- app.services.kanban.worktree_landing::wait_parents_landed (POS: 等待进行中的父任务 merge 落地)

[OUTPUT]
- resolve_base_dir, resolve_repos, resolve_workspace, resolve_extra_workspaces, create_worktree, merge_task_worktree
- worktree_dir, _sanitize_git_branch, _worktree_branch_name (分支名消毒/唯一化，测试直接引用)

[POS]
Git worktree 生命周期编排：resolve workspace path、创建 per-task worktree，
以及把完成的 task worktree merge 回目标分支。git 命令全部委托 harness 的 git_workspace 工具集；
本模块只决定目录、分支命名与 task 语义。一个任务可横跨多个仓库（工作目录 + ``extra_repos``）：
每个仓库各有自己的 worktree、自己的 merge 锁与自己的 merge 结果，互不牵连。
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from myrm_agent_harness.api import KanbanStore
from myrm_agent_harness.api.git_workspace import (
    WorktreeCreateError,
    add_worktree,
    commit_if_dirty,
    commits_ahead,
    delete_branch,
    is_valid_branch_name,
    merge_branch,
    merge_lock,
    run_git,
)
from myrm_agent_harness.toolkits.kanban.types import KanbanTask, TaskEventKind

from app.services.kanban.task_runner.worktree.cleanup import cleanup_repo_worktree
from app.services.kanban.task_runner.worktree.merge import _ensure_target_branch_checked_out
from app.services.kanban.worktree_landing import wait_parents_landed
from app.services.workspace.git_identity import AGENT_IDENTITY

logger = logging.getLogger(__name__)

WORKTREE_DIR_NAME = ".worktrees"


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


async def resolve_repos(store: KanbanStore, task: KanbanTask) -> tuple[str, ...]:
    """Every repository the task works in: its working folder first, then the further ones it spans.

    A task without a working folder works in none: the further repositories extend the working folder, not replace it.
    """
    base_dir = await resolve_base_dir(store, task)
    if base_dir is None:
        return ()
    return (base_dir, *(repo for repo in task.extra_repos if repo != base_dir))


def worktree_dir(base_dir: str, branch: str, task_id: str) -> str:
    safe_name = branch.replace("/", "-").replace("\\", "-")
    return os.path.join(base_dir, WORKTREE_DIR_NAME, f"{safe_name}-{task_id[:8]}")


async def _local_branch_exists(base_dir: str, branch: str) -> bool:
    if not is_valid_branch_name(branch):
        return False
    try:
        result = await run_git(("show-ref", "--verify", "--quiet", f"refs/heads/{branch}"), cwd=base_dir, timeout=10)
    except OSError:
        return False
    return result.returncode == 0


async def create_worktree(base_dir: str, branch: str, task_id: str) -> str | WorktreeCreateError:
    """Create a per-task worktree cut from the target branch tip when present, else HEAD."""
    worktree_path = worktree_dir(base_dir, branch, task_id)
    unique_branch = _worktree_branch_name(branch, task_id)

    if Path(worktree_path).exists():
        logger.info("Worktree already exists at %s for task %s", worktree_path, task_id[:8])
        return worktree_path

    start_point = f"refs/heads/{branch}" if await _local_branch_exists(base_dir, branch) else "HEAD"
    return await add_worktree(
        base_dir,
        unique_branch,
        worktree_path,
        context="kanban task",
        start_point=start_point,
        exclude_dir_name=WORKTREE_DIR_NAME,
    )


async def _workspace_in(store: KanbanStore, task: KanbanTask, repo: str) -> str:
    """The folder ``task`` works in inside ``repo``: a worktree of its own when it has a branch, else ``repo`` itself.

    A repository whose worktree cannot be created is worked in directly, as the working folder is: git refusing a
    folder must not stop the task from running.
    """
    if not task.branch:
        return repo

    worktree_path = worktree_dir(repo, task.branch, task.task_id)
    created = not Path(worktree_path).exists()
    result = await create_worktree(repo, task.branch, task.task_id)
    if isinstance(result, str):
        if created:
            payload: dict[str, object] = {"branch": task.branch, "worktree_path": result}
            if task.extra_repos:
                payload["repo"] = repo
            await store.append_event(task.task_id, TaskEventKind.BRANCH_SWITCHED, payload=payload)
        return result

    logger.warning(
        "Worktree creation failed for task %s in %s (reason=%s), falling back to the repository itself",
        task.task_id[:8],
        repo,
        result.reason.value,
    )
    return repo


async def resolve_workspace(store: KanbanStore, task: KanbanTask) -> str | None:
    base_dir = await resolve_base_dir(store, task)
    if not base_dir:
        return None

    # A worktree is cut from the repository as it is now, so parents whose merge is still in flight must land first;
    # a task without a branch works in base_dir itself, which those merges are writing to.
    await wait_parents_landed(store, task)
    return await _workspace_in(store, task, base_dir)


async def resolve_extra_workspaces(store: KanbanStore, task: KanbanTask) -> tuple[str, ...]:
    """The folders ``task`` works in inside its further repositories, in the order of ``task.extra_repos``.

    Asked after ``resolve_workspace``, which has already waited for the parents' merges to land.
    """
    repos = await resolve_repos(store, task)
    return tuple([await _workspace_in(store, task, repo) for repo in repos[1:]])


async def merge_task_worktree(store: KanbanStore, task: KanbanTask) -> tuple[bool, list[str]]:
    """Merge a completed task's worktree commits back into its target branch.

    Returns (success, conflict_files).  On success ``conflict_files`` is empty;
    on conflict the worktree and its unique branch are preserved so the
    operator can resolve manually — commits are never silently dropped — and
    the merge is rolled back so later merges on the same repo are not blocked.
    Merges on the same base_dir are serialized to avoid racing on git's shared
    index.

    A task that spans several repositories is merged repository by repository, each under its own lock and on its
    own: one that cannot land keeps its worktree and branch while the others land, and a later call finds the landed
    ones gone and only meets the blocked ones again. The files and repositories of the failures are named with their
    repository's folder, a repository blocked without file conflicts by the folder alone.
    """
    if not task.branch:
        return True, []

    repos = await resolve_repos(store, task)
    merged_all = True
    failures: list[str] = []
    for repo in repos:
        async with merge_lock(repo):
            merged, files = await _merge_task_worktree_locked(task, repo, task.branch)
        if merged:
            continue
        merged_all = False
        if len(repos) == 1:
            failures.extend(files)
        else:
            failures.extend([f"{repo}: {name}" for name in files] or [repo])
    return merged_all, failures


async def _merge_task_worktree_locked(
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
    if not await commit_if_dirty(path, message=f"Auto-commit kanban task {task.task_id[:8]}", identity=AGENT_IDENTITY):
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
        await cleanup_repo_worktree(base_dir, path, task.task_id, force=True)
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

    outcome = await merge_branch(base_dir, unique_branch, f"Merge kanban task {task.task_id[:8]}", identity=AGENT_IDENTITY)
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
    await cleanup_repo_worktree(base_dir, path, task.task_id, force=True)
    await delete_branch(base_dir, unique_branch)
    return True, []
