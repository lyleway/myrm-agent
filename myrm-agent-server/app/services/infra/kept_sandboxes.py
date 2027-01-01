"""Sandboxes a permanently deleted chat leaves on disk because another chat still works in them.

[INPUT]
- app.config.settings::settings (POS: the harness directory the registry file lives in)

[OUTPUT]
- kept_names: the sandbox folder names kept on purpose
- keep: register sandboxes that must stay on disk
- release: unregister sandboxes that are gone or no longer needed

[POS]
The registry only records which sandboxes are kept; ``sandbox_cleanup`` decides when one goes, once no chat works in it and no
copy depends on it. Each write replaces the file atomically, so a crash leaves either the old or the new registry. A damaged
registry is read as empty with a WARNING: its sandboxes then stay on disk, which is safe. The process lock orders the writes
of this process only: two server processes could lose an entry, which keeps a folder on disk longer and never removes one
that is in use.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Iterable
from pathlib import Path

from app.config.settings import settings

logger = logging.getLogger(__name__)

_REGISTRY_FILE = "kept_sandboxes.json"
_lock = threading.Lock()


def _registry_path() -> Path:
    return Path(settings.database.harness_dir) / _REGISTRY_FILE


def _read() -> set[str]:
    try:
        loaded: object = json.loads(_registry_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return set()
    except ValueError as exc:
        # Bytes that are not UTF-8 are a ValueError too, so a damaged file reads as empty whatever the damage.
        logger.warning("Kept sandbox registry is unreadable, treating it as empty: %s", exc)
        return set()
    if not isinstance(loaded, list) or not all(isinstance(name, str) for name in loaded):
        logger.warning("Kept sandbox registry is not a list of folder names, treating it as empty")
        return set()
    return {name for name in loaded if isinstance(name, str)}


def _write(names: set[str]) -> None:
    path = _registry_path()
    staged = path.with_name(f"{_REGISTRY_FILE}.tmp")
    staged.write_text(json.dumps(sorted(names)), encoding="utf-8")
    os.replace(staged, path)


def kept_names() -> frozenset[str]:
    with _lock:
        return frozenset(_read())


def keep(names: Iterable[str]) -> None:
    with _lock:
        _write(_read() | set(names))


def release(names: Iterable[str]) -> None:
    with _lock:
        _write(_read() - set(names))
