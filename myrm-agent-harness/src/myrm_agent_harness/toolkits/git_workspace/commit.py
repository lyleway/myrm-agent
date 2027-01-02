"""Stage changes and commit them, either whole-tree or for selected literal paths, with an author fallback.

[INPUT]
- operations (POS: HEAD branch and unfinished-operation detection)
- runner::run_git (POS: every command, through the hardened argv)
- types (POS: CommitResult / DeliveryError / DeliveryFailure / GitIdentity)
- worktree::head_only_commits (POS: check whether a clean detached HEAD holds commits nothing else points to)

[OUTPUT]
- identity_settings: ``key=value`` settings for the author keys a repository is missing
- commit_all: stage all changes and commit them; refuses detached HEAD and unresolved merge conflicts
- commit_paths: stage only untracked picks and commit only selected paths without disturbing other staged edits
- commit_if_dirty: the same for a caller that only needs to know the worktree is safe to remove

[POS]
The commit half of ``toolkits.git_workspace``. A repository made by ``git init`` or ``git clone`` often has no author
configured, which makes ``git commit`` fail ("Please tell me who you are"); each missing key is filled from the
caller's identity and a configured author is never overwritten. Hooks and signing are switched off by the hardened
argv, so a commit here runs nothing the repository chose.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from .operations import head_branch, read_head_branch, unfinished_operation
from .runner import delivery_errors, run_git
from .types import DEFAULT_IDENTITY, MESSAGE_CHARS, CommitResult, DeliveryError, DeliveryFailure, GitIdentity
from .worktree import head_only_commits

__all__ = ["commit_all", "commit_if_dirty", "commit_paths", "identity_settings"]

logger = logging.getLogger(__name__)

_IDENTITY_KEYS = r"^user\.(name|email)$"
_UNMERGED_CODES = frozenset({"DD", "AU", "UD", "UA", "DU", "AA", "UU"})


async def identity_settings(repo_dir: str, fallback: GitIdentity = DEFAULT_IDENTITY) -> list[str]:
    """``key=value`` settings for the author keys that are missing on the repository (local and global config).

    Returns ``[]`` when the configuration cannot be read: a commit then fails with git's own message instead of
    silently using an author nobody chose.
    """
    try:
        result = await run_git(("config", "-z", "--get-regexp", _IDENTITY_KEYS), cwd=repo_dir, timeout=5)
    except Exception:
        return []
    configured: set[str] = set()
    if result.returncode == 0:
        for entry in result.stdout.split("\0"):
            key, _, value = entry.partition("\n")
            if value.strip():
                configured.add(key)
    wanted = (("user.name", fallback.name), ("user.email", fallback.email))
    return [f"{key}={value}" for key, value in wanted if key not in configured]


async def _status_lines(worktree_path: str) -> list[str] | None:
    status = await run_git(("status", "--porcelain"), cwd=worktree_path, timeout=10)
    if status.returncode != 0:
        return None
    return [line for line in status.stdout.splitlines() if line.strip()]


async def commit_all(
    worktree_path: str, message: str, *, identity: GitIdentity = DEFAULT_IDENTITY
) -> CommitResult | None:
    """Stage every change (new, edited, deleted) and commit it; ``None`` when there was nothing to commit.

    Raises ``DeliveryError`` when *message* is empty, HEAD is detached, status contains unresolved merge conflicts,
    staging or committing fails, a command runs out of time, or the repository cannot be run git in safely.
    """
    if not message.strip():
        raise DeliveryError(DeliveryFailure.EMPTY_MESSAGE)
    with delivery_errors():
        changes = await _status_lines(worktree_path)
        if changes is None:
            raise DeliveryError(DeliveryFailure.ERROR, "git status failed")
        if await read_head_branch(worktree_path) is None:
            raise DeliveryError(DeliveryFailure.DETACHED_HEAD)
        if any(line[:2] in _UNMERGED_CODES for line in changes):
            raise DeliveryError(DeliveryFailure.UNFINISHED_OPERATION, "Unresolved merge conflict")
        if not changes:
            return None
        added = await run_git(("add", "-A"), cwd=worktree_path, timeout=30)
        if added.returncode != 0:
            raise DeliveryError(DeliveryFailure.ERROR, added.stderr.strip()[:MESSAGE_CHARS])
        committed = await run_git(
            ("commit", "-m", message),
            cwd=worktree_path,
            timeout=30,
            config=await identity_settings(worktree_path, identity),
        )
        if committed.returncode != 0:
            raise DeliveryError(
                DeliveryFailure.ERROR, (committed.stderr.strip() or committed.stdout.strip())[:MESSAGE_CHARS]
            )
        head = await run_git(("rev-parse", "HEAD"), cwd=worktree_path, timeout=10)
        return CommitResult(sha=head.stdout.strip(), files=len(changes))


async def commit_paths(
    worktree_path: str,
    paths: Sequence[str],
    message: str,
    *,
    identity: GitIdentity = DEFAULT_IDENTITY,
) -> CommitResult | None:
    """Commit only *paths* using literal pathspecs without disturbing unrelated staged or unstaged edits.

    Returns ``None`` when *paths* is empty. Only untracked entries among *paths* are passed to ``git add``; the rest go
    directly to ``git commit --only``. If ``git commit`` fails after ``git add``, staging is intentionally left as-is.
    """
    if not message.strip():
        raise DeliveryError(DeliveryFailure.EMPTY_MESSAGE)
    selected = tuple(dict.fromkeys(paths))
    if not selected:
        return None
    if any(not path or "\0" in path for path in selected):
        raise DeliveryError(DeliveryFailure.ERROR, "Invalid path")
    with delivery_errors():
        changes = await _status_lines(worktree_path)
        if changes is None:
            raise DeliveryError(DeliveryFailure.ERROR, "git status failed")
        if await read_head_branch(worktree_path) is None:
            raise DeliveryError(DeliveryFailure.DETACHED_HEAD)
        if await unfinished_operation(worktree_path) is not None or any(
            line[:2] in _UNMERGED_CODES for line in changes
        ):
            raise DeliveryError(DeliveryFailure.UNFINISHED_OPERATION, "Unfinished git operation")
        listed = await run_git(
            ("ls-files", "--others", "--exclude-standard", "-z", "--", *selected),
            cwd=worktree_path,
            timeout=15,
            literal_pathspecs=True,
        )
        if listed.returncode != 0:
            raise DeliveryError(DeliveryFailure.ERROR, listed.stderr.strip()[:MESSAGE_CHARS])
        untracked = [entry for entry in listed.stdout.split("\0") if entry]
        if untracked:
            added = await run_git(
                ("add", "--", *untracked), cwd=worktree_path, timeout=30, literal_pathspecs=True
            )
            if added.returncode != 0:
                raise DeliveryError(DeliveryFailure.ERROR, added.stderr.strip()[:MESSAGE_CHARS])
        committed = await run_git(
            ("commit", "--only", "-m", message, "--", *selected),
            cwd=worktree_path,
            timeout=30,
            config=await identity_settings(worktree_path, identity),
            literal_pathspecs=True,
        )
        if committed.returncode != 0:
            detail = committed.stderr.strip() or committed.stdout.strip()
            lower = detail.lower()
            reason = (
                DeliveryFailure.NOTHING_TO_COMMIT
                if ("nothing to commit" in lower or "no changes added to commit" in lower)
                else DeliveryFailure.ERROR
            )
            raise DeliveryError(reason, detail[:MESSAGE_CHARS])
        head = await run_git(("rev-parse", "HEAD"), cwd=worktree_path, timeout=10)
        return CommitResult(sha=head.stdout.strip(), files=len(selected))


async def commit_if_dirty(worktree_path: str, *, message: str, identity: GitIdentity = DEFAULT_IDENTITY) -> bool:
    """Commit uncommitted changes before a worktree is merged or removed.

    True when the worktree is clean on a branch, clean on a detached HEAD with zero head-only commits, or the commit
    succeeded; False otherwise so the caller keeps the worktree instead of dropping edits or detached commits.
    """
    try:
        if await head_branch(worktree_path) is None:
            changes = await _status_lines(worktree_path)
            if changes is None or changes:
                return False
            return await head_only_commits(worktree_path) == 0
        committed = await commit_all(worktree_path, message, identity=identity)
    except DeliveryError as exc:
        logger.warning("Auto-commit failed in worktree %s: %s", worktree_path, exc.message)
        return False
    except Exception as exc:
        logger.warning("Auto-commit failed for %s: %s", worktree_path, exc)
        return False
    if committed is not None:
        logger.info("Auto-committed dirty worktree at %s", worktree_path)
    return True
