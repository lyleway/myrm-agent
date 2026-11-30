"""Prepare a new worktree so work can start in it: untracked files copied, shared directories linked, a command run.

[INPUT]
- runner::run_git / run_process (POS: the check-ignore queries, and the setup command under the same limits)
- worktree::add_exclude_pattern (POS: files planted here are kept out of the repository's own status)
- types::SetupSpec / SetupResult (POS: what to prepare and what came of it)

[OUTPUT]
- initialize_worktree: copy, link, then run the command; never raises for a path or command that fails

[POS]
A worktree holds only what git tracks, so the files a project needs to run (``.env``, local config) and the directories
that are too big to check out twice (``node_modules``, ``.venv``) are missing. This module plants them. Three rules keep
it safe on a repository the host did not write: only paths relative to the source repository are accepted, none may
reach ``.git`` or leave the repository, and every file or link it plants is excluded from the repository's ``git
status`` unless the repository already ignores it, so a later ``add -A`` can never commit a secret that was copied here.
The command is the *host's user's own* line, never one read from the repository: a repository that could name it would
run code at the moment a worktree is created.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sys
from pathlib import Path, PurePosixPath

from .runner import run_git, run_process
from .types import SetupResult, SetupSpec
from .worktree import add_exclude_pattern

__all__ = ["initialize_worktree"]

logger = logging.getLogger(__name__)

MAX_COPIED_BYTES = 5 * 1024 * 1024
_MAX_MATCHES_PER_PATTERN = 50
_OUTPUT_TAIL_CHARS = 4000


def _safe_relative(pattern: str) -> PurePosixPath | None:
    """*pattern* as a relative path that stays inside the repository, or ``None``. ``**`` is refused so a pattern
    cannot walk a whole tree."""
    normalized = pattern.replace("\\", "/")
    if not normalized or "\0" in normalized or "**" in normalized or normalized.startswith("/"):
        return None
    if normalized.endswith(" "):  # git drops trailing spaces from an ignore pattern, so it could not name this file
        return None
    if len(normalized) > 1 and normalized[1] == ":":  # a drive letter
        return None
    relative = PurePosixPath(normalized)
    if any(part in ("..", ".git") for part in relative.parts):
        return None
    return relative


def _inside(root: str, candidate: str) -> bool:
    real_root = os.path.realpath(root)
    try:
        return os.path.commonpath((real_root, os.path.realpath(candidate))) == real_root
    except ValueError:
        return False


def _exclude_pattern(relative: str) -> str:
    """An anchored ``info/exclude`` line that matches exactly *relative*, whatever characters its name holds."""
    escaped = "".join(f"\\{char}" if char in "*?[\\" else char for char in relative)
    return f"/{escaped}"


async def _exclude_unless_ignored(worktree_path: str, relative: str) -> None:
    ignored = await run_git(("check-ignore", "-q", "--", relative), cwd=worktree_path, timeout=10)
    if ignored.returncode == 0:
        return
    await add_exclude_pattern(worktree_path, _exclude_pattern(relative))


def _copy_one(worktree_path: str, source: Path, destination: Path) -> bool:
    if not _inside(worktree_path, str(destination.parent)) or os.path.lexists(destination):
        return False
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    return True


async def _copy_files(source_root: str, worktree_path: str, patterns: tuple[str, ...]) -> tuple[list[str], list[str]]:
    copied: list[str] = []
    skipped: list[str] = []
    for pattern in patterns:
        relative = _safe_relative(pattern)
        if relative is None:
            skipped.append(pattern)
            continue
        matches = sorted(Path(source_root).glob(str(relative)))[:_MAX_MATCHES_PER_PATTERN]
        if not matches:
            skipped.append(pattern)
        for match in matches:
            name = match.relative_to(source_root).as_posix()
            usable = (
                match.is_file()
                and not match.is_symlink()
                and _inside(source_root, str(match))
                and match.stat().st_size <= MAX_COPIED_BYTES
                and ".git" not in match.relative_to(source_root).parts
            )
            if usable and await asyncio.to_thread(_copy_one, worktree_path, match, Path(worktree_path) / name):
                await _exclude_unless_ignored(worktree_path, name)
                copied.append(name)
            else:
                skipped.append(name)
    return copied, skipped


async def _link_directories(
    source_root: str, worktree_path: str, paths: tuple[str, ...]
) -> tuple[list[str], list[str]]:
    linked: list[str] = []
    skipped: list[str] = []
    for item in paths:
        relative = _safe_relative(item)
        if relative is None or any(char in item for char in "*?["):
            skipped.append(item)
            continue
        source = Path(source_root) / relative
        destination = Path(worktree_path) / relative
        if (
            not source.exists()
            or not _inside(source_root, str(source))
            or not _inside(worktree_path, str(destination.parent))
            or os.path.lexists(destination)
        ):
            skipped.append(item)
            continue
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(os.path.realpath(source), destination, target_is_directory=source.is_dir())
        except OSError as exc:  # Windows without the privilege to create symlinks
            logger.info("Could not link %s into %s: %s", relative, worktree_path, exc)
            skipped.append(item)
            continue
        await _exclude_unless_ignored(worktree_path, relative.as_posix())
        linked.append(relative.as_posix())
    return linked, skipped


async def _run_command(source_root: str, worktree_path: str, command: str, timeout: float) -> tuple[bool, str]:
    argv = ["cmd", "/c", command] if sys.platform == "win32" else ["/bin/sh", "-c", command]
    env = {**os.environ, "GIT_WORKSPACE_SOURCE": source_root, "GIT_WORKSPACE_PATH": worktree_path}
    try:
        result = await run_process(argv, cwd=worktree_path, env=env, timeout=timeout)
    except TimeoutError:
        return False, f"The setup command did not finish within {int(timeout)} seconds."
    except OSError as exc:
        return False, str(exc)[:_OUTPUT_TAIL_CHARS]
    return result.returncode == 0, (result.stdout + result.stderr)[-_OUTPUT_TAIL_CHARS:]


async def initialize_worktree(source_root: str, worktree_path: str, spec: SetupSpec) -> SetupResult:
    """Copy ``spec.copy`` and link ``spec.link`` from *source_root* into *worktree_path*, then run ``spec.command``
    there. A path that cannot be planted is skipped, a failing command is reported in the result: the worktree itself
    is already usable either way. The command's output is the last 4000 characters of the first MiB each pipe wrote."""
    copied, skipped_copy = await _copy_files(source_root, worktree_path, spec.copy)
    linked, skipped_link = await _link_directories(source_root, worktree_path, spec.link)
    command_ok: bool | None = None
    tail = ""
    if spec.command:
        command_ok, tail = await _run_command(source_root, worktree_path, spec.command, spec.timeout)
    return SetupResult(tuple(copied), tuple(linked), tuple(skipped_copy + skipped_link), command_ok, tail)
