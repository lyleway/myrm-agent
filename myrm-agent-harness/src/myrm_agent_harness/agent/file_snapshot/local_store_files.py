"""Blocking file work of the file-copy snapshot store: the files a snapshot holds, what changed since, the copy back.

[INPUT]
- core.security.path::is_sensitive_file (POS: path security domain)
- .types::FileChange (POS: One file's change between a snapshot and the workspace)

[OUTPUT]
DEFAULT_EXCLUDES, MAX_FILE_SIZE: the directories and the file size a snapshot leaves out.
FileState, RecordedFile, scan_workspace: the files a snapshot would hold with the size and mtime each has now,
    and the size and mtime a manifest recorded for one.
unchanged_since: whether a scan equals the tree a stored manifest describes.
changes_since: the deleted, modified and added files of a workspace against a manifest.
copy_back: put the files a snapshot holds back over the workspace's.

[POS]
Synchronous, thread-safe functions. The store runs them through ``asyncio.to_thread``: walking and copying a workspace
of thousands of files holds a thread for seconds, and the event loop must not wait for it.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import NamedTuple, TypedDict

from myrm_agent_harness.core.security.path import is_sensitive_file

from .types import FileChange

# Default patterns to exclude from snapshots
DEFAULT_EXCLUDES: frozenset[str] = frozenset(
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
        # OS files
        ".DS_Store",
        "Thumbs.db",
        # Agent runtime (artifact vault, etc.)
        ".agent",
        # Workspace runtime metadata directory
        ".myrm",
    }
)

# Max file size to snapshot (10 MB)
MAX_FILE_SIZE = 10 * 1024 * 1024

# A timestamp equal to the stored one proves nothing for a file written within the clock's granularity of the snapshot
# (2 s on FAT): the file may have changed again with the same size under the same stamp.
_TIMESTAMP_DOUBT_S = 2.0


class FileState(NamedTuple):
    size: int
    mtime: float


class RecordedFile(TypedDict):
    size: int
    mtime: float


def scan_workspace(workspace: Path) -> dict[str, FileState]:
    """Every file a snapshot of ``workspace`` holds, keyed by its path relative to ``workspace``."""
    found: dict[str, FileState] = {}
    for root, dirs, files in os.walk(workspace):
        # Filter excluded directories in-place
        dirs[:] = [d for d in dirs if d not in DEFAULT_EXCLUDES]
        for filename in files:
            src = Path(root) / filename
            rel_path = str(src.relative_to(workspace))

            # Credentials never enter a snapshot: they would be copied out of the workspace into snapshot
            # storage on every turn, and a snapshot is a copy of the whole tree rather than of the one file
            # a guard was asked about.
            if is_sensitive_file(rel_path):
                continue

            try:
                stat = src.stat()
            except OSError:
                continue
            if stat.st_size <= MAX_FILE_SIZE:
                found[rel_path] = FileState(stat.st_size, stat.st_mtime)
    return found


def unchanged_since(current: Mapping[str, FileState], manifest: Mapping[str, object]) -> bool:
    """Whether ``current`` is the tree ``manifest`` describes.

    The files are the same, each has the stored size and mtime, and none was written close enough to the snapshot
    for an equal timestamp to hide a later write.
    """
    recorded = manifest.get("files")
    created_at = manifest.get("created_at")
    if not isinstance(recorded, dict) or not isinstance(created_at, int | float) or recorded.keys() != current.keys():
        return False
    doubtful_from = created_at - _TIMESTAMP_DOUBT_S
    for rel_path, state in current.items():
        meta = recorded[rel_path]
        if not isinstance(meta, dict) or state.mtime >= doubtful_from:
            return False
        if meta.get("size") != state.size or meta.get("mtime") != state.mtime:
            return False
    return True


def changes_since(workspace: Path, recorded: Mapping[str, RecordedFile]) -> list[FileChange]:
    """The deleted, modified and added files of ``workspace`` against the files a snapshot recorded."""
    changes: list[FileChange] = []
    for rel_path, meta in recorded.items():
        current = workspace / rel_path
        if not current.exists():
            changes.append(FileChange(path=rel_path, change_type="deleted", old_size=meta.get("size")))
        elif current.stat().st_mtime > meta.get("mtime", 0):
            changes.append(
                FileChange(
                    path=rel_path,
                    change_type="modified",
                    old_size=meta.get("size"),
                    new_size=current.stat().st_size,
                )
            )

    # A file the snapshot never held reads as added; credentials and oversized files are never held.
    for rel_path, state in scan_workspace(workspace).items():
        if rel_path not in recorded:
            changes.append(FileChange(path=rel_path, change_type="added", new_size=state.size))
    return changes


def copy_back(files_dir: Path, working_dir: str, relative_paths: Iterable[str]) -> tuple[int, str | None]:
    """Copy the snapshot's files over the workspace's; return how many were restored and the error that stopped the copy.

    A file the snapshot no longer holds is skipped. The count is of the files restored before the error, so a restore
    that fails still reports how far it got.
    """
    restored = 0
    try:
        for rel_path in relative_paths:
            src = files_dir / rel_path
            if not src.exists():
                continue
            dst = Path(working_dir) / rel_path
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            restored += 1
    except Exception as e:
        return restored, str(e)
    return restored, None
