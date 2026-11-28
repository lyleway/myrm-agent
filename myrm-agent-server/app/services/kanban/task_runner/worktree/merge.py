"""Git command helpers for merging a task worktree back into its target branch.

[INPUT]
- myrm_agent_harness.api.git_workspace (POS: 经加固 git argv 的 `run_git` 与分支名校验 `is_valid_branch_name`)

[OUTPUT]
- _branch_has_commits, _ensure_target_branch_checked_out

[POS]
合并前置 git 步骤：判断是否有可合并提交、确保 merge 落在目标分支。
由 worktree.lifecycle.merge_task_worktree 调用。自动提交未提交改动与合并本身委托 harness 的
git_workspace 工具集（kanban 与会话 worktree 共用一份，避免语义漂移）。
"""

from __future__ import annotations

import logging

from myrm_agent_harness.api.git_workspace import is_valid_branch_name, run_git

logger = logging.getLogger(__name__)


async def _branch_has_commits(base_dir: str, branch: str, target_branch: str) -> bool:
    """Check whether a worktree branch has commits ahead of its merge target.

    ``git rev-list --count target..branch`` counts commits on ``branch`` not
    reachable from ``target``; a non-zero count means the merge would add
    something.  Falls back to True so a failed lookup never silently skips a
    merge that should happen.
    """
    try:
        result = await run_git(
            ("rev-list", "--count", "--end-of-options", f"{target_branch}..{branch}"), cwd=base_dir, timeout=10
        )
        if result.returncode != 0:
            return True
        return result.stdout.strip() != "0"
    except Exception:
        return True


async def _ensure_target_branch_checked_out(base_dir: str, target_branch: str) -> bool:
    """Ensure the merge target branch is checked out in base_dir.

    A task's target branch is normally the repo's current branch, but an
    explicit target branch may differ.  Check it out (creating it from HEAD
    on first use) so the merge lands on the branch the user asked for.
    Returns True when base_dir is on the target branch.

    Unusable branch names (starting with ``-`` or containing git-forbidden
    characters) are rejected rather than fed to ``git checkout``, where they
    would be parsed as options — the caller preserves the worktree instead.
    """
    if not is_valid_branch_name(target_branch):
        logger.warning("Unusable target branch %r; merge skipped", target_branch)
        return False
    try:
        current = await run_git(("rev-parse", "--abbrev-ref", "HEAD"), cwd=base_dir, timeout=10)
        if current.returncode == 0 and current.stdout.strip() == target_branch:
            return True

        branch_exists = await run_git(
            ("show-ref", "--verify", "--quiet", f"refs/heads/{target_branch}"), cwd=base_dir, timeout=10
        )
        checkout = ("checkout", target_branch) if branch_exists.returncode == 0 else ("checkout", "-b", target_branch)
        result = await run_git(checkout, cwd=base_dir, timeout=30)
        if result.returncode != 0:
            logger.warning(
                "Failed to switch base_dir to target branch %s: %s",
                target_branch,
                result.stderr.strip()[:200],
            )
            return False
        return True
    except Exception as exc:
        logger.warning("Failed to ensure target branch %s: %s", target_branch, exc)
        return False
