"""Inspect the current HEAD state and any unfinished git operation in a working tree.

[INPUT]
- runner::run_git (POS: every command, through the hardened argv)

[OUTPUT]
- UNFINISHED_MARKERS: the git-dir markers that indicate an operation still in progress
- read_head_branch: current local branch name, or ``None`` when detached (propagates ``OSError``)
- head_branch: current local branch name, or ``None`` when detached or unreadable
- unfinished_operation: name of an in-progress git operation marker, or ``None``

[POS]
Read-only leaf helper of ``toolkits.git_workspace`` so commit and cleanup callers can refuse detached HEADs and
unresolved in-progress operations instead of committing conflict markers or losing detached commits.
"""

from __future__ import annotations

import os
from pathlib import Path

from .runner import run_git

__all__ = ["UNFINISHED_MARKERS", "head_branch", "read_head_branch", "unfinished_operation"]

UNFINISHED_MARKERS: tuple[str, ...] = (
    "MERGE_HEAD",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "rebase-merge",
    "rebase-apply",
    "BISECT_LOG",
)


async def read_head_branch(worktree_path: str) -> str | None:
    """Return the checked-out local branch name, or ``None`` when HEAD is detached or not on ``refs/heads/``."""
    result = await run_git(("symbolic-ref", "-q", "HEAD"), cwd=worktree_path, timeout=10)
    if result.returncode != 0:
        return None
    ref = result.stdout.strip()
    if not ref.startswith("refs/heads/"):
        return None
    branch = ref.removeprefix("refs/heads/")
    return branch or None


async def head_branch(worktree_path: str) -> str | None:
    """Return the checked-out local branch name, or ``None`` when detached or unreadable."""
    try:
        return await read_head_branch(worktree_path)
    except OSError:
        return None


async def unfinished_operation(worktree_path: str) -> str | None:
    """Return the first present marker in ``UNFINISHED_MARKERS`` resolved via ``rev-parse --git-path``, or ``None``."""
    args: list[str] = ["rev-parse"]
    for marker in UNFINISHED_MARKERS:
        args.extend(("--git-path", marker))
    try:
        result = await run_git(tuple(args), cwd=worktree_path, timeout=10)
    except OSError:
        return None
    if result.returncode != 0:
        return None
    resolved = result.stdout.splitlines()
    if len(resolved) != len(UNFINISHED_MARKERS):
        return None
    base = Path(worktree_path)
    for marker, raw in zip(UNFINISHED_MARKERS, resolved, strict=True):
        if not raw:
            continue
        candidate = Path(raw) if Path(raw).is_absolute() else base / raw
        if os.path.lexists(candidate):
            return marker
    return None
