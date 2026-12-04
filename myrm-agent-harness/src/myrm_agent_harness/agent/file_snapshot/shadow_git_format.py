"""The texts the shadow git store exchanges with git: project and commit identifiers, the message a snapshot is
committed with, and the diff git reports.

[INPUT]
- .types::FileChange, SnapshotTrigger (POS: Data types for file snapshot operations.)

[OUTPUT]
- project_hash: the per-project key of a workspace.
- is_commit_id: whether a text is a full commit id.
- CommitFields: the trigger, description and metadata a commit message records.
- format_commit_message: the commit message a snapshot is stored with.
- parse_commit_message: the fields a commit message records, read back.
- parse_changes: the file changes of ``git diff-tree`` name-status and numstat output.

[POS]
Pure text functions of the shadow git store. The message format is written and read here and nowhere else, so what
``take_snapshot`` stores is exactly what ``list_snapshots`` reads back.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

from .types import FileChange, SnapshotTrigger

_CHANGE_TYPES = {"A": "added", "D": "deleted", "M": "modified"}
_COMMIT_ID_RE = re.compile(r"^[0-9a-f]{40}$")


def project_hash(working_dir: str) -> str:
    """Deterministic per-project key: the first 16 hex digits of the SHA-256 of the workspace's resolved path."""
    absolute = str(Path(working_dir).expanduser().resolve())
    return hashlib.sha256(absolute.encode()).hexdigest()[:16]


def is_commit_id(value: str) -> bool:
    """Whether ``value`` is a full commit id, the only form a snapshot id takes."""
    return bool(_COMMIT_ID_RE.match(value))


class CommitFields(NamedTuple):
    trigger: SnapshotTrigger
    description: str
    metadata: dict[str, object]


def format_commit_message(
    trigger: SnapshotTrigger,
    description: str,
    working_dir: Path,
    timestamp: float,
    metadata: dict[str, object] | None,
) -> str:
    """The message of a snapshot commit: a title line, then ``key=value`` lines the reader parses."""
    lines = [
        f"snapshot {trigger.value}: {description}",
        "",
        f"trigger={trigger.value}",
        f"timestamp={timestamp}",
        f"working_dir={working_dir}",
    ]
    if metadata:
        lines.append(f"metadata={json.dumps(metadata, separators=(',', ':'))}")
    return "\n".join(lines)


def parse_commit_message(lines: Iterable[str]) -> CommitFields:
    """The fields recorded in the body lines of a snapshot commit message.

    A trigger this version does not know reads as manual, and a ``metadata=`` line that is no JSON object reads as no
    metadata, so a commit written by another version is still listed.
    """
    trigger = SnapshotTrigger.MANUAL
    description = ""
    metadata: dict[str, object] = {}
    for line in lines:
        if line.startswith("trigger="):
            trigger = SnapshotTrigger.from_stored(line.split("=", 1)[1])
        elif line.startswith("metadata="):
            with contextlib.suppress(json.JSONDecodeError):
                parsed = json.loads(line.split("=", 1)[1])
                if isinstance(parsed, dict):
                    metadata = parsed
        elif line.startswith("snapshot "):
            # The title line reads "snapshot {trigger}: {description}"; only the description is the business text.
            description = line.split(": ", 1)[1] if ": " in line else ""
    return CommitFields(trigger, description, metadata)


def _line_stats(numstat: str) -> dict[str, tuple[int | None, int | None]]:
    """Lines added and deleted per path from ``--numstat`` output; ``None`` for a binary file, which git marks ``-``."""
    stats: dict[str, tuple[int | None, int | None]] = {}
    for line in numstat.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        added, deleted, path = parts
        stats[path] = (int(added) if added != "-" else None, int(deleted) if deleted != "-" else None)
    return stats


def parse_changes(name_status: str, numstat: str, workspace: Path) -> list[FileChange]:
    """The file changes ``git diff-tree -r`` reports with ``--name-status`` and ``--numstat``, sized from ``workspace``."""
    stats = _line_stats(numstat)
    changes: list[FileChange] = []
    for line in name_status.splitlines():
        parts = line.split("\t", 1)
        if len(parts) != 2:
            continue
        status, path = parts[0].strip(), parts[1].strip()
        change_type = _CHANGE_TYPES.get(status, "modified")
        new_size: int | None = None
        if change_type != "deleted":
            with contextlib.suppress(OSError):
                new_size = (workspace / path).stat().st_size
        lines_added, lines_deleted = stats.get(path, (None, None))
        changes.append(
            FileChange(
                path=path,
                change_type=change_type,
                new_size=new_size,
                lines_added=lines_added,
                lines_deleted=lines_deleted,
            )
        )
    return changes
