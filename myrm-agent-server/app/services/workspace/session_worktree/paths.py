"""Where the isolated copies of a chat live, what they are called, and how a chat's paths move between a folder and its copy.

[INPUT]
- app.config.settings::get_settings (POS: harness_dir, the host-owned directory that also holds every chat workspace)

[OUTPUT]
- worktrees_root: the one directory every isolated copy lives under
- worktree_path_for: where one chat's copy of one repository goes
- is_session_worktree_path: whether a path lies below that directory
- is_within: whether a path is a folder or a file at or below another
- preferred_branch: the branch name a chat's copies start from
- remap: a path moved from below one folder to the same place below another
- first_of_each_path: access roots with a repeated path listed once

[POS]
Pure path rules (no I/O beyond resolving symlinks). The directory belongs to the host, not to the repository and not to
the user's folder, so deleting a copy never needs a rule about which folders the app may delete: anything below the root is
the app's own.
"""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Iterable, Mapping
from pathlib import Path

from app.config.settings import get_settings

_DIRECTORY_NAME = "session-worktrees"
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")
_CHAT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def worktrees_root() -> Path:
    return Path(os.path.realpath(get_settings().database.harness_dir)) / _DIRECTORY_NAME


def _slug(text: str) -> str:
    return _UNSAFE.sub("-", text).strip(".-") or "repo"


def worktree_path_for(chat_id: str, source_root: str) -> Path:
    """``<root>/<chat>/<repository name>-<hash of its path>``: two repositories that share a name stay apart.

    Raises ``ValueError`` for a chat id that cannot name a directory.
    """
    if not _CHAT_ID.fullmatch(chat_id):
        raise ValueError("chat id cannot name a directory")
    digest = hashlib.sha256(source_root.encode("utf-8")).hexdigest()[:8]
    return worktrees_root() / chat_id / f"{_slug(Path(source_root).name)}-{digest}"


def is_session_worktree_path(path: str) -> bool:
    """Whether ``path`` lies strictly below the directory every isolated copy lives in."""
    try:
        relative = Path(os.path.realpath(path)).relative_to(worktrees_root())
    except ValueError:
        return False
    return bool(relative.parts)


def is_within(path: str, root: str) -> bool:
    """Whether ``path`` is ``root`` or lies below it, once symlinks are resolved."""
    return Path(os.path.realpath(path)).is_relative_to(os.path.realpath(root))


def preferred_branch(chat_id: str) -> str:
    return f"myrm/chat-{_slug(chat_id)[:8].strip('.-') or 'chat'}"


def remap(path: str, old_root: str, new_root: str) -> str | None:
    """``path`` moved from below ``old_root`` to the same place below ``new_root``; ``None`` when it is not below it."""
    try:
        relative = Path(os.path.realpath(path)).relative_to(os.path.realpath(old_root))
    except ValueError:
        return None
    return str(Path(new_root) / relative)


def first_of_each_path(roots: Iterable[Mapping[str, object]]) -> list[dict[str, object]]:
    """The access roots with a repeated path listed once, as its first entry, in the order they came in.

    Moving a chat's roots between a folder and its copy can bring two of them to the same place.
    """
    first: dict[str, dict[str, object]] = {}
    for root in roots:
        first.setdefault(str(root.get("path", "")), dict(root))
    return list(first.values())
