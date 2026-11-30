"""Tell a copy that is a repository of its own from a directory that merely lies inside one.

[INPUT]
- myrm_agent_harness.api.git_workspace (POS: one hardened git command, the repository a directory belongs to)
- .types (POS: the refusal a client can tell apart)

[OUTPUT]
- is_own_status / is_own_repository: whether a status read in a copy, or the copy's directory, is a repository of its own
- require_own_repository: refuse a copy whose directory git reads as part of a repository around it

[POS]
A copy is a git worktree: a ``.git`` file in its directory ties it to its repository. When that file is gone, git looks in
the folders above and reads the copy as a folder of whatever repository contains it, and the user's home directory or a
host directory under a version-controlled folder may be one. A commit, a push or a removal "in the copy" would then act on
that other repository, so every step that treats the copy as a repository first asks that the repository it finds is the
copy's own.
"""

from __future__ import annotations

import os

from myrm_agent_harness.api.git_workspace import RepositoryStatus, run_git

from .types import SessionWorktreeError, SessionWorktreeFailure

_PROBE_SECONDS = 10.0


def is_own_status(status: RepositoryStatus | None, path: str) -> bool:
    """Whether ``status`` (read with ``path`` as the working directory) is the status of a repository rooted at ``path``."""
    return status is not None and os.path.realpath(status.root) == os.path.realpath(path)


async def is_own_repository(path: str) -> bool:
    """Whether the repository git finds from ``path`` is rooted at ``path`` itself."""
    try:
        found = await run_git(("rev-parse", "--show-toplevel"), cwd=path, timeout=_PROBE_SECONDS)
    except OSError:  # git cannot be run safely here, ran out of time, or the directory is gone
        return False
    root = found.stdout.strip()
    return found.returncode == 0 and bool(root) and os.path.realpath(root) == os.path.realpath(path)


async def require_own_repository(path: str) -> None:
    """Refuse with ``UNREADABLE`` unless ``path`` is a repository of its own."""
    if not await is_own_repository(path):
        raise SessionWorktreeError(SessionWorktreeFailure.UNREADABLE)
