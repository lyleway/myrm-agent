"""Sandboxed landing of a task branch into a target branch without ever switching the user's checkout.

[INPUT]
- commit::identity_settings (POS: fallback author for the merge commit)
- operations::head_branch, unfinished_operation (POS: detached HEAD and in-progress operation guards)
- runner::run_git (POS: every command, through the hardened argv)
- types::DEFAULT_IDENTITY, GitIdentity
- worktree::head_only_commits, is_valid_branch_name

[OUTPUT]
- LandingStatus: landed / noop / conflict / refused
- LandingResult: outcome status, conflict file list, merge commit SHA, and log-facing refusal reason
- recover_interrupted_landing: restore a task worktree left detached by an interrupted landing
- land_branch: recover interrupted landing state, merge inside the task worktree, and advance the target ref safely

[POS]
Replaces in-place merges on the user's checkout. The merge commit is built on a detached HEAD inside the task worktree,
then advanced into the target branch via ``merge --ff-only`` (when checked out cleanly) or ``update-ref`` CAS (when
not checked out), refusing whenever any worktree is rebasing or bisecting the target branch.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from .commit import identity_settings
from .operations import head_branch, unfinished_operation
from .runner import run_git
from .types import DEFAULT_IDENTITY, MESSAGE_CHARS, GitIdentity
from .worktree import head_only_commits, is_valid_branch_name

__all__ = ["LandingResult", "LandingStatus", "land_branch", "recover_interrupted_landing"]

logger = logging.getLogger(__name__)


class LandingStatus(StrEnum):
    LANDED = "landed"
    NOOP = "noop"
    CONFLICT = "conflict"
    REFUSED = "refused"


@dataclass(frozen=True, slots=True)
class LandingResult:
    status: LandingStatus
    conflicts: tuple[str, ...] = ()
    merge_commit: str | None = None
    reason: str = ""


async def _git_path(cwd: str, name: str) -> Path | None:
    res = await run_git(("rev-parse", "--git-path", name), cwd=cwd, timeout=10)
    if res.returncode != 0 or not res.stdout.strip():
        return None
    raw = res.stdout.strip()
    path = Path(raw)
    return path if path.is_absolute() else Path(cwd) / path


def _read_first_line(path: Path | None) -> str | None:
    if path is None or not path.is_file():
        return None
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            return handle.readline().strip()
    except OSError:
        return None


async def _is_clean(worktree_path: str) -> bool:
    status = await run_git(("status", "--porcelain"), cwd=worktree_path, timeout=10)
    return status.returncode == 0 and not status.stdout.strip()


async def _rev_parse_ref(cwd: str, ref: str) -> str | None:
    res = await run_git(("rev-parse", "--verify", "--quiet", ref), cwd=cwd, timeout=10)
    sha = res.stdout.strip()
    return sha if res.returncode == 0 and sha else None


async def _is_ancestor(cwd: str, ancestor: str, descendant: str) -> bool:
    res = await run_git(("merge-base", "--is-ancestor", ancestor, descendant), cwd=cwd, timeout=10)
    return res.returncode == 0


async def _restore_task_branch(worktree_path: str, task_branch: str) -> None:
    res = await run_git(("checkout", task_branch), cwd=worktree_path, timeout=30)
    if res.returncode != 0:
        logger.warning("Failed to restore task branch %s in %s: %s", task_branch, worktree_path, res.stderr.strip())


async def recover_interrupted_landing(worktree_path: str, task_branch: str, message: str) -> None:
    """Recover the three interrupted landing states left in the task worktree; leave foreign states untouched.

    Safe to call before ``commit_if_dirty`` so an interrupted ``MERGE_HEAD`` conflict or an unadvanced merge commit on
    a detached HEAD returns to *task_branch* instead of being blocked by auto-commit.
    """
    subject = message.splitlines()[0].strip() if message.strip() else ""
    if not subject or not is_valid_branch_name(task_branch):
        return
    try:
        if await head_branch(worktree_path) is not None:
            return
        op = await unfinished_operation(worktree_path)
        if op == "MERGE_HEAD":
            msg_path = await _git_path(worktree_path, "MERGE_MSG")
            if _read_first_line(msg_path) != subject:
                return
            aborted = await run_git(("merge", "--abort"), cwd=worktree_path, timeout=15)
            if aborted.returncode != 0:
                logger.warning("Failed to abort interrupted merge in %s: %s", worktree_path, aborted.stderr.strip())
                return
            await _restore_task_branch(worktree_path, task_branch)
            return
        if op is not None or not await _is_clean(worktree_path):
            return
        parents_res = await run_git(("rev-list", "--parents", "-1", "HEAD"), cwd=worktree_path, timeout=10)
        subj_res = await run_git(("log", "-1", "--format=%s", "HEAD"), cwd=worktree_path, timeout=10)
        task_tip = await _rev_parse_ref(worktree_path, f"refs/heads/{task_branch}")
        parts = parents_res.stdout.strip().split()
        if (
            parents_res.returncode == 0
            and len(parts) == 3
            and task_tip is not None
            and parts[2] == task_tip
            and subj_res.returncode == 0
            and subj_res.stdout.strip() == subject
        ):
            await _restore_task_branch(worktree_path, task_branch)
            return
        if await head_only_commits(worktree_path) == 0:
            await _restore_task_branch(worktree_path, task_branch)
    except OSError as exc:
        logger.warning("Could not recover interrupted landing in %s: %s", worktree_path, exc)


async def _target_checkout_state(repo_dir: str, target_branch: str) -> tuple[bool, str | None]:
    """Return ``(busy, checked_out_wt)`` for *target_branch* across every live linked worktree.

    ``git worktree list`` reports rebasing or bisecting worktrees as detached, so inspect each live worktree's
    ``rebase-merge/head-name``, ``rebase-apply/head-name``, and ``BISECT_START`` explicitly. Prunable entries or
    directories already removed from disk are skipped so an unrelated stale worktree cannot block the whole repository.
    """
    listed = await run_git(("worktree", "list", "--porcelain"), cwd=repo_dir, timeout=10)
    if listed.returncode != 0:
        return True, None
    target_ref = f"refs/heads/{target_branch}"
    worktrees: list[tuple[str, str | None, bool]] = []
    current_path: str | None = None
    current_branch: str | None = None
    current_prunable = False
    for line in [*listed.stdout.splitlines(), ""]:
        if line.startswith("worktree "):
            current_path = line.removeprefix("worktree ")
            current_branch = None
            current_prunable = False
        elif line.startswith("branch "):
            current_branch = line.removeprefix("branch ")
        elif line.startswith("prunable"):
            current_prunable = True
        elif not line and current_path is not None:
            worktrees.append((current_path, current_branch, current_prunable))
            current_path = None
            current_branch = None
            current_prunable = False
    checked_out: str | None = None
    for wt_path, wt_branch, is_prunable in worktrees:
        if is_prunable or not Path(wt_path).is_dir():
            continue
        for rel in ("rebase-merge/head-name", "rebase-apply/head-name"):
            if _read_first_line(await _git_path(wt_path, rel)) == target_ref:
                return True, None
        bisect = _read_first_line(await _git_path(wt_path, "BISECT_START"))
        if bisect is not None and bisect.removeprefix("refs/heads/") == target_branch:
            return True, None
        if wt_branch == target_ref:
            checked_out = wt_path
    return False, checked_out


async def _ensure_target_exists(repo_dir: str, target_branch: str) -> bool:
    target_ref = f"refs/heads/{target_branch}"
    if await _rev_parse_ref(repo_dir, target_ref) is not None:
        return True
    created = await run_git(("branch", target_branch, "HEAD"), cwd=repo_dir, timeout=10)
    if created.returncode == 0:
        return True
    return await _rev_parse_ref(repo_dir, target_ref) is not None


async def _advance_target(
    repo_dir: str, target_branch: str, t0: str, merge_sha: str
) -> tuple[bool, bool, str]:
    """Advance *target_branch* from *t0* to *merge_sha*. Returns ``(landed, retryable, reason)``."""
    busy, checked_out = await _target_checkout_state(repo_dir, target_branch)
    if busy:
        return False, False, f"target branch {target_branch} is busy in rebase or bisect"
    target_ref = f"refs/heads/{target_branch}"
    current = await _rev_parse_ref(repo_dir, target_ref)
    if current != t0:
        return False, current is not None, "target branch moved concurrently"
    if checked_out is not None:
        ff = await run_git(("merge", "--ff-only", merge_sha), cwd=checked_out, timeout=30)
        if ff.returncode == 0:
            return True, False, ""
        after = await _rev_parse_ref(repo_dir, target_ref)
        if after is not None and after != t0:
            return False, True, "target branch moved during fast-forward"
        return False, False, ff.stderr.strip()[:MESSAGE_CHARS] or "fast-forward refused"
    updated = await run_git(("update-ref", target_ref, merge_sha, t0), cwd=repo_dir, timeout=10)
    if updated.returncode == 0:
        return True, False, ""
    after = await _rev_parse_ref(repo_dir, target_ref)
    if after is not None and after != t0:
        return False, True, "target branch moved during update-ref"
    return False, False, updated.stderr.strip()[:MESSAGE_CHARS] or "update-ref refused"


async def land_branch(
    repo_dir: str,
    worktree_path: str,
    task_branch: str,
    target_branch: str,
    message: str,
    *,
    identity: GitIdentity = DEFAULT_IDENTITY,
    max_attempts: int = 4,
) -> LandingResult:
    """Merge *task_branch* into *target_branch* inside *worktree_path*, keeping the user's checkout untouched."""
    if not is_valid_branch_name(task_branch) or not is_valid_branch_name(target_branch):
        return LandingResult(LandingStatus.REFUSED, reason="invalid branch name")
    subject = message.splitlines()[0].strip() if message.strip() else ""
    if not subject:
        return LandingResult(LandingStatus.REFUSED, reason="empty merge message")
    try:
        await recover_interrupted_landing(worktree_path, task_branch, message)
        if await head_branch(worktree_path) != task_branch:
            return LandingResult(LandingStatus.REFUSED, reason="worktree HEAD is not on task branch")
        if (op := await unfinished_operation(worktree_path)) is not None:
            return LandingResult(LandingStatus.REFUSED, reason=f"worktree has unfinished operation: {op}")
        if not await _is_clean(worktree_path):
            return LandingResult(LandingStatus.REFUSED, reason="worktree is dirty or unreadable")
        task_tip = await _rev_parse_ref(worktree_path, f"refs/heads/{task_branch}")
        if task_tip is None:
            return LandingResult(LandingStatus.REFUSED, reason="task branch missing")
        if not await _ensure_target_exists(repo_dir, target_branch):
            return LandingResult(LandingStatus.REFUSED, reason="cannot create target branch")

        target_ref = f"refs/heads/{target_branch}"
        for _ in range(max(1, max_attempts)):
            t0 = await _rev_parse_ref(repo_dir, target_ref)
            if t0 is None:
                return LandingResult(LandingStatus.REFUSED, reason="target branch unreadable")
            if await _is_ancestor(worktree_path, task_tip, t0):
                return LandingResult(LandingStatus.NOOP)
            busy, _ = await _target_checkout_state(repo_dir, target_branch)
            if busy:
                return LandingResult(LandingStatus.REFUSED, reason=f"target branch {target_branch} is busy")
            try:
                detached = await run_git(("checkout", "--detach", t0), cwd=worktree_path, timeout=30)
                if detached.returncode != 0:
                    return LandingResult(LandingStatus.REFUSED, reason=detached.stderr.strip()[:MESSAGE_CHARS])
                merged = await run_git(
                    ("merge", "--no-ff", "-m", message, f"refs/heads/{task_branch}"),
                    cwd=worktree_path,
                    timeout=60,
                    config=await identity_settings(worktree_path, identity),
                )
                if merged.returncode != 0:
                    diff = await run_git(
                        ("diff", "--name-only", "-z", "--diff-filter=U"), cwd=worktree_path, timeout=10
                    )
                    conflicts = tuple(item for item in diff.stdout.split("\0") if item) if diff.returncode == 0 else ()
                    await run_git(("merge", "--abort"), cwd=worktree_path, timeout=15)
                    if conflicts:
                        return LandingResult(LandingStatus.CONFLICT, conflicts=conflicts)
                    return LandingResult(LandingStatus.REFUSED, reason=merged.stderr.strip()[:MESSAGE_CHARS])
                merge_sha = await _rev_parse_ref(worktree_path, "HEAD")
                if merge_sha is None:
                    return LandingResult(LandingStatus.REFUSED, reason="cannot read merge commit")
                landed, retryable, reason = await _advance_target(repo_dir, target_branch, t0, merge_sha)
                if landed:
                    return LandingResult(LandingStatus.LANDED, merge_commit=merge_sha)
                if not retryable:
                    return LandingResult(LandingStatus.REFUSED, reason=reason)
            finally:
                await _restore_task_branch(worktree_path, task_branch)
        return LandingResult(LandingStatus.REFUSED, reason="target branch moved too many times")
    except OSError as exc:
        logger.warning("Landing %s into %s failed: %s", task_branch, target_branch, exc)
        return LandingResult(LandingStatus.REFUSED, reason=str(exc)[:MESSAGE_CHARS])
