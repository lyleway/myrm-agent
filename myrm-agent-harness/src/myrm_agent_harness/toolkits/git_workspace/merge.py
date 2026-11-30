"""Merge one branch into the checked-out branch and leave the repository usable either way.

[INPUT]
- runner::run_git (POS: every command, through the hardened argv)
- commit::identity_settings (POS: the author keys a merge commit needs)
- types::GitIdentity (POS: the fallback author)

[OUTPUT]
- MergeOutcome: whether the merge landed, the files in conflict and git's message
- merge_branch: ``merge --no-ff`` with an author fallback; rolled back on any failure
- conflict_files: files with unresolved conflicts
- abort_merge: roll back an in-progress merge

[POS]
The merge half of ``toolkits.git_workspace``. A merge writes the shared index of the checkout, so callers hold
``runner.merge_lock`` around it. A merge that fails for any reason is aborted: a lingering ``MERGE_HEAD`` would block
every later merge into the same repository.
"""

from __future__ import annotations

import logging
from typing import NamedTuple

from .commit import identity_settings
from .runner import run_git
from .types import DEFAULT_IDENTITY, GitIdentity
from .worktree import is_valid_branch_name

__all__ = ["MergeOutcome", "abort_merge", "conflict_files", "merge_branch"]

logger = logging.getLogger(__name__)


class MergeOutcome(NamedTuple):
    merged: bool
    conflicts: list[str]
    stderr: str


async def conflict_files(base_dir: str) -> list[str]:
    """Files with unresolved merge conflicts in *base_dir*, or ``[]`` when there are none."""
    try:
        result = await run_git(("diff", "--name-only", "--diff-filter=U"), cwd=base_dir, timeout=10)
    except Exception:
        return []
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


async def abort_merge(base_dir: str) -> None:
    """Roll back an in-progress merge so *base_dir* stays usable. A failed abort (other than the benign "no merge to
    abort") is logged: a lingering ``MERGE_HEAD`` that blocks later merges must not go unnoticed."""
    try:
        result = await run_git(("merge", "--abort"), cwd=base_dir, timeout=15)
        if result.returncode != 0 and "MERGE_HEAD missing" not in result.stderr:
            logger.warning(
                "git merge --abort failed in %s (rc=%d): %s", base_dir, result.returncode, result.stderr.strip()[:200]
            )
    except Exception as exc:
        logger.warning("Failed to abort merge in %s: %s", base_dir, exc)


async def merge_branch(
    base_dir: str, branch: str, message: str, *, identity: GitIdentity = DEFAULT_IDENTITY
) -> MergeOutcome:
    """Merge *branch* into the checked-out branch of *base_dir* with ``--no-ff``.

    On failure the merge is rolled back so *base_dir* does not linger mid-merge; ``conflicts`` is empty for failures
    that are not conflicts. Callers decide how to tell the user.
    """
    if not is_valid_branch_name(branch):
        return MergeOutcome(False, [], "Invalid branch name")
    try:
        result = await run_git(
            ("merge", "--no-ff", branch, "-m", message),
            cwd=base_dir,
            timeout=60,
            config=await identity_settings(base_dir, identity),
        )
        if result.returncode == 0:
            return MergeOutcome(True, [], "")
        conflicts = await conflict_files(base_dir)
        await abort_merge(base_dir)
        return MergeOutcome(False, conflicts, result.stderr.strip())
    except Exception as exc:
        # A missing binary, a timeout or a corrupt repository must still roll the merge back.
        logger.warning("Merge of %s in %s failed: %s", branch, base_dir, exc)
        await abort_merge(base_dir)
        return MergeOutcome(False, [], "")
