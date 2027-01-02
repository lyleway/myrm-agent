"""Detect repositories configured with Git LFS filters before pushing without hooks.

[INPUT]
- runner::run_git (POS: lists tracked ``.gitattributes`` and resolves ``info/attributes`` through the hardened argv)

[OUTPUT]
- tracks_lfs: True when any tracked ``.gitattributes`` or ``info/attributes`` enables ``filter=lfs``

[POS]
Pre-push guard helper for ``toolkits.git_workspace``. Because hardened pushes disable repository hooks, Git LFS's
``pre-push`` hook never runs; detecting ``filter=lfs`` lets delivery refuse the push instead of uploading bare pointers.
"""

from __future__ import annotations

import re
from pathlib import Path

from .runner import run_git

__all__ = ["tracks_lfs"]

_LFS_FILTER = re.compile(r"(?:^|\s)filter=lfs(?:\s|$)")
_MAX_ATTR_BYTES = 1024 * 1024


def _file_tracks_lfs(path: Path, *, containment_root: Path | None) -> bool:
    if path.is_symlink():
        return False
    try:
        resolved = path.resolve()
        if containment_root is not None and not resolved.is_relative_to(containment_root):
            return False
        if not resolved.is_file():
            return False
        total = 0
        with resolved.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                total += len(line)
                if total > _MAX_ATTR_BYTES:
                    break
                if line.lstrip().startswith("#"):
                    continue
                if _LFS_FILTER.search(line):
                    return True
    except OSError:
        return False
    return False


async def tracks_lfs(worktree_path: str) -> bool:
    """Return True when tracked ``.gitattributes`` or ``info/attributes`` contains an uncommented ``filter=lfs``.

    Symlinks and untracked ``.gitattributes`` files are ignored. ``GitHardeningError`` and ``TimeoutError`` propagate
    so delivery callers map them to their own error reasons.
    """
    listing = await run_git(("ls-files", "-z", "--", ":(glob)**/.gitattributes"), cwd=worktree_path, timeout=10)
    if listing.returncode != 0:
        return False
    base = Path(worktree_path)
    root_resolved = base.resolve()
    for rel in listing.stdout.split("\0"):
        if rel and _file_tracks_lfs(base / rel, containment_root=root_resolved):
            return True

    info = await run_git(("rev-parse", "--git-path", "info/attributes"), cwd=worktree_path, timeout=10)
    if info.returncode != 0:
        return False
    raw_info = info.stdout.strip()
    if not raw_info:
        return False
    info_path = Path(raw_info) if Path(raw_info).is_absolute() else base / raw_info
    return _file_tracks_lfs(info_path, containment_root=None)
