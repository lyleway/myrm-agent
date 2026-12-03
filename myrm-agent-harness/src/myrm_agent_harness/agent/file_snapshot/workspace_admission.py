"""Which workspaces and files a snapshot admits: one rule set for both stores.

A snapshot is a full copy of a workspace, taken at the start of every agent turn. These rules keep that copy away from
the filesystem root, the home directory, a tree too large to copy on every turn, and the dependency, build and cache
directories nobody restores.

[INPUT]
- (none)

[OUTPUT]
- EXCLUDED_DIRS: the directory names no snapshot walks into.
- MAX_FILE_SIZE, MAX_FILE_COUNT: the file size and the file count a snapshot is limited to.
- RefusalReason, WorkspaceRefusedError: why a workspace is refused, as a ``ValueError`` the caller can tell apart.
- too_many_files: the refusal for a workspace beyond a file limit.
- resolve_workspace: the directory a snapshot is taken of, or the refusal.
- walk_admitted: the directories of a workspace a snapshot reads, with their file names.
- require_within_file_limit: the refusal for a workspace that holds more files than a snapshot may.

[POS]
Admission rules of the file snapshot subsystem. Both stores refuse a missing workspace, the filesystem root and the
home directory through ``resolve_workspace``, walk the same directories through ``walk_admitted`` and read the same
``MAX_FILE_COUNT``. The file-copy store counts the files it holds, the git store counts file names, so a credential or
an oversized file counts only in the git store.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from enum import StrEnum
from pathlib import Path

EXCLUDED_DIRS: frozenset[str] = frozenset(
    {
        # Version control
        ".git",
        ".hg",
        ".svn",
        # Dependencies
        "node_modules",
        ".venv",
        "venv",
        "env",
        # Build output
        "dist",
        "build",
        "target",
        "out",
        ".next",
        ".nuxt",
        "__pycache__",
        # Caches
        ".cache",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        # Editor settings
        ".idea",
        ".vscode",
        # Agent runtime (artifact vault, etc.)
        ".agent",
        # Workspace runtime metadata directory
        ".myrm",
    }
)

# Max file size to snapshot (10 MB)
MAX_FILE_SIZE = 10 * 1024 * 1024

# Max number of files one snapshot holds: a workspace beyond it is refused, because scanning and copying it on every
# turn would stall the turn it is meant to protect.
MAX_FILE_COUNT = 50_000


class RefusalReason(StrEnum):
    """Why a workspace is refused; the values are the stable codes an API reports."""

    MISSING = "workspace_missing"
    ROOT_OR_HOME = "workspace_root_or_home"
    TOO_MANY_FILES = "workspace_too_many_files"


class WorkspaceRefusedError(ValueError):
    """A workspace a snapshot must not be taken of: ``reason`` names the rule, the message says it in words."""

    def __init__(self, reason: RefusalReason, message: str) -> None:
        super().__init__(message)
        self.reason = reason


def too_many_files(limit: int) -> WorkspaceRefusedError:
    """The refusal for a workspace that holds more than ``limit`` files."""
    return WorkspaceRefusedError(RefusalReason.TOO_MANY_FILES, f"Workspace exceeds file count limit ({limit})")


def _home_directory() -> Path | None:
    try:
        return Path.home().resolve()
    except RuntimeError:  # the user running the process has no home directory
        return None


def resolve_workspace(working_dir: str) -> Path:
    """The directory ``working_dir`` names; ``WorkspaceRefusedError`` when a snapshot of it must be refused.

    A missing directory has nothing to snapshot. The filesystem root and the home directory are not workspaces of a
    turn: copying one would carry every file of the machine, or of the user, into snapshot storage.
    """
    workspace = Path(working_dir).expanduser().resolve()
    if not workspace.is_dir():
        raise WorkspaceRefusedError(RefusalReason.MISSING, f"Workspace does not exist: {working_dir}")
    if workspace == Path(workspace.anchor) or workspace == _home_directory():
        raise WorkspaceRefusedError(
            RefusalReason.ROOT_OR_HOME, f"Refusing to snapshot root or home directory: {workspace}"
        )
    return workspace


def walk_admitted(workspace: Path) -> Iterator[tuple[str, list[str]]]:
    """The ``(directory, file names)`` pairs of ``workspace`` outside ``EXCLUDED_DIRS``, parents before children.

    A symbolic link to a directory is never entered and is no file.
    """
    for root, dirs, files in os.walk(workspace):
        dirs[:] = [name for name in dirs if name not in EXCLUDED_DIRS]
        yield root, files


def require_within_file_limit(workspace: Path) -> None:
    """``WorkspaceRefusedError`` when ``workspace`` holds more than ``MAX_FILE_COUNT`` files outside ``EXCLUDED_DIRS``.

    The walk stops at the first file beyond the limit, so a workspace too large to snapshot is never walked to its end.
    It reads names only: no file is opened or measured, so a credential or an oversized file, which a snapshot leaves
    out, still counts.
    """
    count = 0
    for _root, files in walk_admitted(workspace):
        count += len(files)
        if count > MAX_FILE_COUNT:
            raise too_many_files(MAX_FILE_COUNT)
