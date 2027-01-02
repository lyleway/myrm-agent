"""Linked worktrees and the branches they carry: create, test for edits, remove.

[INPUT]
- runner::run_git (POS: every command, through the hardened argv)
- types (POS: WorktreeCreateError / WorktreeErrorReason)

[OUTPUT]
- is_valid_branch_name: whether a name is a branch git accepts and no option can be mistaken for
- add_worktree: a new linked worktree on a new (or reset) branch cut from a start point
- attach_branch: create and check out a branch at the current detached HEAD
- remove_worktree: ``git worktree remove --force`` for a worktree whose edits the caller has already secured
- worktree_is_dirty: fail-closed check for uncommitted edits
- delete_branch: ``branch -D``, or ``branch -d`` which refuses a branch whose commits never reached the current one
- branch_only_commits: how many commits only one branch holds, which is what deleting it would lose
- head_only_commits: how many commits HEAD alone holds, reachable from no branch, remote or tag
- prune_worktrees: forget the worktrees whose directory is gone
- unused_branch_name: a name no local branch has, so a new worktree never resets somebody's commits
- add_exclude_pattern / exclude_directory: keep a path, or a directory inside the repository, out of its ``git status``
- classify_git_error: git's stderr as a ``WorktreeErrorReason``

[POS]
The worktree half of ``toolkits.git_workspace``. Callers decide where a worktree lives and when it goes; this module
only runs the git commands, so the same code serves a task runner that cuts worktrees inside the repository and a host
that keeps them in a directory of its own.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from pathlib import Path

from myrm_agent_harness.core.security.safe_git import GitHardeningError

from .runner import run_git
from .types import MESSAGE_CHARS, WorktreeCreateError, WorktreeErrorReason

__all__ = [
    "add_exclude_pattern",
    "add_worktree",
    "attach_branch",
    "branch_only_commits",
    "classify_git_error",
    "delete_branch",
    "exclude_directory",
    "head_only_commits",
    "is_valid_branch_name",
    "prune_worktrees",
    "remove_worktree",
    "unused_branch_name",
    "worktree_is_dirty",
]

logger = logging.getLogger(__name__)

# ``git check-ref-format``: control characters, space and ``~ ^ : ? * [ \``, a ``..`` or ``@{`` anywhere, a component
# that starts with ``.`` or ends with ``.lock``, a leading, trailing or doubled ``/``, a trailing ``.``, and ``@`` alone.
_FORBIDDEN_IN_BRANCH = re.compile(r"[\x00-\x20\x7f~^:?*\[\\]|\.\.|@\{|//")


def is_valid_branch_name(name: str) -> bool:
    """True when *name* is a branch git accepts; a leading ``-`` is refused so it is never read as an option."""
    if not name or name == "@" or name.startswith(("-", "/")) or name.endswith(("/", ".")):
        return False
    if _FORBIDDEN_IN_BRANCH.search(name):
        return False
    return not any(part.startswith(".") or part.endswith(".lock") for part in name.split("/"))


def classify_git_error(stderr: str) -> WorktreeErrorReason:
    """The reason in git's last ``fatal:`` line. Earlier lines are progress ("Preparing worktree (new branch 'x')"),
    and their words must not decide the verdict."""
    lines = stderr.splitlines()
    fatal = next((line for line in reversed(lines) if line.lower().startswith(("fatal:", "error:"))), stderr)
    lower = fatal.lower()
    if "already checked out" in lower or "used by worktree" in lower:
        return WorktreeErrorReason.ALREADY_CHECKED_OUT
    if "a branch named" in lower and "already exists" in lower:
        return WorktreeErrorReason.BRANCH_EXISTS
    if "already exists" in lower:
        return WorktreeErrorReason.PATH_EXISTS
    if "not a git repository" in lower:
        return WorktreeErrorReason.NOT_GIT_REPO
    return WorktreeErrorReason.ERROR


async def worktree_is_dirty(path: str) -> bool:
    """True when a worktree has uncommitted changes (untracked, modified, staged). Fails closed: a status that cannot
    be read must not let a cleanup delete a worktree that may hold edits."""
    try:
        result = await run_git(("status", "--porcelain"), cwd=path, timeout=10)
        return result.returncode != 0 or bool(result.stdout.strip())
    except Exception:
        return True


async def add_exclude_pattern(repo_dir: str, pattern: str) -> None:
    """Append *pattern* to the repository's own ``info/exclude`` (never committed, shared by its worktrees), once."""
    result = await run_git(("rev-parse", "--path-format=absolute", "--git-common-dir"), cwd=repo_dir, timeout=5)
    if result.returncode != 0:
        return
    await asyncio.to_thread(_append_exclude_line, Path(result.stdout.strip()) / "info" / "exclude", pattern)


async def exclude_directory(base_dir: str, dir_name: str) -> None:
    """List ``/<dir_name>/`` in the repository's ``info/exclude`` so a directory kept inside the repository does not
    fill its ``git status``. A failure only costs a noisy status, so it is logged and never raised."""
    try:
        await add_exclude_pattern(base_dir, f"/{dir_name}/")
    except Exception as exc:
        logger.debug("Failed to exclude %s/ in %s: %s", dir_name, base_dir, exc)


def _append_exclude_line(exclude_path: Path, line: str) -> None:
    try:
        current = exclude_path.read_text(encoding="utf-8")
    except OSError:
        current = ""
    if any(existing.strip() == line for existing in current.split("\n")):
        return
    exclude_path.parent.mkdir(parents=True, exist_ok=True)
    prefix = "\n" if current and not current.endswith("\n") else ""
    with open(exclude_path, "a", encoding="utf-8") as handle:
        handle.write(f"{prefix}{line}\n")


async def add_worktree(
    base_dir: str,
    branch: str,
    worktree_path: str,
    *,
    context: str,
    start_point: str = "HEAD",
    exclude_dir_name: str | None = None,
    timeout: float = 30.0,
) -> str | WorktreeCreateError:
    """Create a linked worktree on *branch* (created, or reset when it exists) cut from *start_point*.

    *exclude_dir_name* is the bare name of the directory the worktree sits in when that is inside the repository (it
    is excluded from ``git status`` first). *context* names the owner in the logs, *timeout* is how long git may take to
    check the files out (a large repository needs more than a small one). Returns the path, or the reason it could not
    be made; a branch name or start point that git could read as an option is refused.
    """
    if not is_valid_branch_name(branch) or not start_point or start_point.startswith("-"):
        return WorktreeCreateError(reason=WorktreeErrorReason.ERROR, message="Invalid branch name or start point")
    try:
        os.makedirs(os.path.dirname(worktree_path), exist_ok=True)
        if exclude_dir_name:
            await exclude_directory(base_dir, exclude_dir_name)
        result = await run_git(
            ("worktree", "add", "--force", "-B", branch, worktree_path, start_point), cwd=base_dir, timeout=timeout
        )
        if result.returncode != 0:
            stderr = result.stderr.strip()
            reason = classify_git_error(stderr)
            logger.warning(
                "git worktree add failed for %s (rc=%d, reason=%s): %s",
                context,
                result.returncode,
                reason.value,
                stderr[:MESSAGE_CHARS],
            )
            return WorktreeCreateError(reason=reason, message=stderr[:MESSAGE_CHARS])
        logger.info("Created %s worktree at %s (branch=%s)", context, worktree_path, branch)
        return worktree_path
    except GitHardeningError as exc:
        logger.warning("Refused to create %s worktree, git cannot be run safely: %s", context, exc)
        return WorktreeCreateError(reason=WorktreeErrorReason.UNSAFE_REPOSITORY, message=str(exc)[:MESSAGE_CHARS])
    except Exception as exc:
        logger.warning("Failed to create %s worktree: %s", context, exc)
        return WorktreeCreateError(reason=WorktreeErrorReason.ERROR, message=str(exc)[:MESSAGE_CHARS])


async def attach_branch(worktree_path: str, branch: str) -> bool:
    """Create and check out *branch* at the current HEAD (``checkout -b``); False on invalid name or git failure."""
    if not is_valid_branch_name(branch):
        return False
    try:
        result = await run_git(("checkout", "-b", branch), cwd=worktree_path, timeout=10)
    except OSError:
        return False
    return result.returncode == 0


async def remove_worktree(base_dir: str, worktree_path: str, *, context: str) -> bool:
    """Remove a worktree directory with ``git worktree remove --force``; True when it is gone. The caller checks for
    edits first (``worktree_is_dirty``): this only runs the removal."""
    try:
        result = await run_git(("worktree", "remove", "--force", worktree_path), cwd=base_dir, timeout=30)
        if result.returncode == 0:
            logger.info("Cleaned up %s worktree at %s", context, worktree_path)
            return True
        logger.warning("git worktree remove failed (rc=%d): %s", result.returncode, result.stderr.strip())
        return False
    except Exception as exc:
        logger.warning("Failed to clean up %s worktree: %s", context, exc)
        return False


async def delete_branch(base_dir: str, branch: str, *, merged_only: bool = False) -> bool:
    """Delete a local branch, unconditionally (``-D``) or, with *merged_only*, only when its commits reached the
    current branch (``-d``) so they stay reachable. True when the branch is gone."""
    if not is_valid_branch_name(branch):
        return False
    try:
        result = await run_git(("branch", "-d" if merged_only else "-D", branch), cwd=base_dir, timeout=10)
        if result.returncode != 0:
            logger.debug("Branch %s already gone or not deletable: %s", branch, result.stderr.strip())
            return False
        return True
    except GitHardeningError as exc:
        logger.warning("Refused to delete branch %s, git cannot be run safely: %s", branch, exc)
        return False
    except Exception as exc:
        logger.debug("Branch delete failed for %s: %s", branch, exc)
        return False


async def branch_only_commits(base_dir: str, branch: str) -> int | None:
    """How many commits are reachable from the local *branch* and from no other branch, remote-tracking branch or tag.

    Deleting a branch loses exactly these. ``None`` when git could not tell (a name that is not a branch, a branch that
    does not exist, git not safe to run): a caller must then keep the branch.
    """
    if not is_valid_branch_name(branch):
        return None
    try:
        # ``--exclude`` takes the name relative to ``refs/heads`` and only applies to the ``--branches`` that follows it.
        result = await run_git(
            (
                "rev-list",
                "--count",
                f"refs/heads/{branch}",
                "--not",
                f"--exclude={branch}",
                "--branches",
                "--remotes",
                "--tags",
            ),
            cwd=base_dir,
            timeout=10,
        )
    except OSError:  # git cannot be run safely here, ran out of time, or the directory is gone
        return None
    if result.returncode != 0:
        return None
    try:
        return int(result.stdout.strip())
    except ValueError:
        return None


async def head_only_commits(worktree_path: str) -> int | None:
    """How many commits are reachable from ``HEAD`` and from no branch, remote-tracking branch or tag.

    Returns ``None`` when git cannot answer, so callers fail closed and preserve the worktree.
    """
    try:
        result = await run_git(
            ("rev-list", "--count", "HEAD", "--not", "--branches", "--remotes", "--tags"),
            cwd=worktree_path,
            timeout=10,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    try:
        return int(result.stdout.strip())
    except ValueError:
        return None


async def prune_worktrees(base_dir: str) -> None:
    """Forget the linked worktrees of *base_dir* whose directory no longer exists. A failure only leaves them listed, so
    it is logged and never raised."""
    try:
        result = await run_git(("worktree", "prune"), cwd=base_dir, timeout=30)
    except OSError as exc:  # git cannot be run safely here, ran out of time, or the directory is gone
        logger.warning("Could not prune the worktrees of %s: %s", base_dir, exc)
        return
    if result.returncode != 0:
        logger.warning("git worktree prune failed in %s: %s", base_dir, result.stderr.strip()[:MESSAGE_CHARS])


async def unused_branch_name(base_dir: str, preferred: str) -> str:
    """*preferred*, or *preferred* with the first ``-2``, ``-3``... that no local branch of *base_dir* has or lies under.

    ``add_worktree`` resets a branch that already exists, which would throw its commits away; a host that wants a fresh
    branch asks for a name first. Raises ``ValueError`` for a *preferred* that is not a valid branch name and ``OSError``
    when git cannot list the branches (a name picked without knowing them could reset one) or when a branch stands in
    the way of every name below it (git cannot hold ``a`` and ``a/b`` together).
    """
    if not is_valid_branch_name(preferred):
        raise ValueError("preferred must be a valid branch name")
    result = await run_git(("for-each-ref", "--format=%(refname)", "refs/heads"), cwd=base_dir, timeout=10)
    if result.returncode != 0 or result.truncated:
        reason = "too many branches to list" if result.truncated else result.stderr.strip()[:MESSAGE_CHARS]
        raise OSError(f"git could not list the branches of {base_dir}: {reason}")
    taken = set(result.stdout.splitlines())
    parts = preferred.split("/")
    for depth in range(1, len(parts)):
        above = "/".join(parts[:depth])
        if f"refs/heads/{above}" in taken:
            raise OSError(f"the branch {above!r} stands in the way of any branch below it")

    def free(name: str) -> bool:
        ref = f"refs/heads/{name}"
        return ref not in taken and not any(existing.startswith(f"{ref}/") for existing in taken)

    candidate, number = preferred, 2
    while not free(candidate):
        candidate, number = f"{preferred}-{number}", number + 1
    return candidate
