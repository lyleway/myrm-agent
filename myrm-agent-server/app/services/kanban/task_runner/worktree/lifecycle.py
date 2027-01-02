"""Git worktree lifecycle orchestration for KanbanTaskRunner.

[INPUT]
- myrm_agent_harness.api::KanbanStore (POS: Public protocol re-exports; KanbanStore defined in toolkits.kanban.protocols.)
- myrm_agent_harness.toolkits.kanban.types (POS: Kanban domain types.)
- myrm_agent_harness.api.git_workspace (POS: 经加固 git argv 的 worktree add/分支删除/auto-commit/沙箱 landing、per-repository merge 锁、分支名校验与 WorktreeCreateError)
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
    LandingStatus,
    WorktreeCreateError,
    add_worktree,
    commit_if_dirty,
    delete_branch,
    is_valid_branch_name,
    land_branch,
    merge_lock,
    recover_interrupted_landing,
    run_git,
)
from myrm_agent_harness.toolkits.kanban.types import KanbanTask, TaskEventKind

from app.services.kanban.task_runner.worktree.cleanup import cleanup_repo_worktree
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


async def _is_ancestor(base_dir: str, ancestor_ref: str, descendant_ref: str) -> bool:
    try:
        res = await run_git(("merge-base", "--is-ancestor", ancestor_ref, descendant_ref), cwd=base_dir, timeout=10)
    except OSError:
        return False
    return res.returncode == 0


async def _merge_task_worktree_locked(
    task: KanbanTask,
    base_dir: str,
    branch: str,
) -> tuple[bool, list[str]]:
    unique_branch = _worktree_branch_name(branch, task.task_id)
    path = worktree_dir(base_dir, branch, task.task_id)
    if not Path(path).exists():
        if not is_valid_branch_name(branch):
            return False, []
        if not await _local_branch_exists(base_dir, unique_branch):
            return True, []
        if await _local_branch_exists(base_dir, branch) and await _is_ancestor(
            base_dir, f"refs/heads/{unique_branch}", f"refs/heads/{branch}"
        ):
            return True, []
        logger.warning(
            "Worktree %s missing while branch %s is not contained in %s for task %s; branch preserved",
            path,
            unique_branch,
            branch,
            task.task_id[:8],
        )
        return False, []

    if not is_valid_branch_name(branch):
        logger.warning(
            "Unusable target branch %r for task %s; merge skipped, worktree preserved",
            branch,
            task.task_id[:8],
        )
        return False, []

    merge_message = f"Merge kanban task {task.task_id[:8]}"
    await recover_interrupted_landing(path, unique_branch, merge_message)

    if not await commit_if_dirty(path, message=f"Auto-commit kanban task {task.task_id[:8]}", identity=AGENT_IDENTITY):
        logger.warning(
            "Cannot commit dirty worktree %s for task %s; merge skipped, worktree preserved for manual handling",
            path,
            task.task_id[:8],
        )
        return False, []

    outcome = await land_branch(
        base_dir,
        path,
        unique_branch,
        branch,
        merge_message,
        identity=AGENT_IDENTITY,
    )
    if outcome.status is LandingStatus.CONFLICT:
        logger.warning(
            "Merge of task %s branch %s into %s conflicted (%d file(s))",
            task.task_id[:8],
            unique_branch,
            branch,
            len(outcome.conflicts),
        )
        return False, list(outcome.conflicts)
    if outcome.status is LandingStatus.REFUSED:
        logger.warning(
            "Landing of task %s branch %s into %s refused: %s",
            task.task_id[:8],
            unique_branch,
            branch,
            outcome.reason,
        )
        return False, []
    if not await _is_ancestor(base_dir, f"refs/heads/{unique_branch}", f"refs/heads/{branch}"):
        logger.error(
            "Landing of task %s reported %s but %s is not an ancestor of %s; preserving worktree",
            task.task_id[:8],
            outcome.status.value,
            unique_branch,
            branch,
        )
        return False, []
    logger.info(
        "Landed task %s branch %s into %s (%s)",
        task.task_id[:8],
        unique_branch,
        branch,
        outcome.status.value,
    )
    await cleanup_repo_worktree(base_dir, path, task.task_id, force=True)
    await delete_branch(base_dir, unique_branch)
    return True, []
