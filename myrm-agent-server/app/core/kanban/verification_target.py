"""Resolve the candidate directory and repo/version context bound to a kanban verification.

[INPUT]
- myrm_agent_harness.toolkits.kanban.types::KanbanTask (POS: task domain entity)
- myrm_agent_harness.api.git_workspace::repository_status (POS: read-only git status/HEAD/branch probe)

[OUTPUT]
- VerificationTarget, resolve_verification_target

[POS]
核验目标上下文解析：按任务工作目录/分支与 worktree 约定定位真实候选目录，读取实际核验的仓根、分支与提交；目录不存在或
不可读时以 `readable=False` 标记，供核验器 fail-closed 拒绝。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from myrm_agent_harness.api.git_workspace import repository_status
from myrm_agent_harness.toolkits.kanban.types import KanbanTask

_WORKTREE_DIR_NAME = ".worktrees"


@dataclass(frozen=True, slots=True)
class VerificationTarget:
    """The actual candidate directory/repository/version a criterion is verified against."""

    directory: str | None = None
    repo: str | None = None
    version: str | None = None
    commit: str | None = None
    readable: bool = True
    detail: str = ""
    extra_directories: tuple[str, ...] = field(default_factory=tuple)


def _worktree_candidate(base_dir: str, branch: str, task_id: str) -> str:
    safe_branch = branch.replace("/", "-").replace("\\", "-")
    return os.path.join(base_dir, _WORKTREE_DIR_NAME, f"{safe_branch}-{task_id[:8]}")


def _candidate_directory(base_dir: str, task: KanbanTask) -> str:
    if not task.branch:
        return base_dir
    worktree = _worktree_candidate(base_dir, task.branch, task.task_id)
    if os.path.isdir(worktree):
        return worktree
    return base_dir


async def resolve_verification_target(task: KanbanTask, default_workdir: str | None) -> VerificationTarget:
    """Resolve and probe the candidate directory + git context; unreadable configured targets fail closed."""
    base_dir = task.workspace_path or default_workdir
    if not base_dir:
        return VerificationTarget()
    directory = _candidate_directory(base_dir, task)
    if not os.path.isdir(directory):
        return VerificationTarget(
            directory=directory,
            readable=False,
            detail=f"candidate directory does not exist or is not a directory: {directory}",
        )
    if not os.access(directory, os.R_OK | os.X_OK):
        return VerificationTarget(
            directory=directory,
            readable=False,
            detail=f"candidate directory is not readable: {directory}",
        )

    repo: str | None = None
    version: str | None = None
    commit: str | None = None
    detail = ""
    try:
        status = await repository_status(directory)
    except Exception as exc:
        status = None
        detail = f"git context unreadable: {exc}"
    if status is not None:
        repo = status.root
        version = status.branch
        commit = status.head
    extra_directories = tuple(
        _candidate_directory(repo_dir, task)
        for repo_dir in task.extra_repos
        if repo_dir and repo_dir != base_dir
    )
    return VerificationTarget(
        directory=directory,
        repo=repo,
        version=version,
        commit=commit,
        readable=True,
        detail=detail,
        extra_directories=extra_directories,
    )
