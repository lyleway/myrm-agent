"""On-disk snapshots of one message: a sealed JSON list that every writer adds to and none replaces.

An undo reads the one file its message id names, and that file is fed by more than one store. A tool call runs in a task
that copies the run's context before any store is bound to it, so each call records into a store of its own; calls made in
one model step persist at the same moment; a turn that goes on after an approval records in a second run under the same
message id. A writer that wrote only its own store would take the rows of every other writer out of the file, so a write
merges its rows into what the file holds. Every reader of the rows (the undo, its review, the cumulative diff) takes the
first row of each file, so the file keeps no other.

[INPUT]
- agent.file_snapshot.sealed_io::atomic_sealed_write, verify_and_load_sealed (POS: File snapshot subsystem component ensuring zero-corruption persistence)

[OUTPUT]
- SNAPSHOTS_DIR_NAME: the directory under a workspace root that holds the snapshot files
- SnapshotRow: TypedDict — one change as it is stored
- session_dir: the directory of a session's message files
- message_file: the file of one message
- read_rows: the rows a message file holds (none when it is missing or damaged)
- merge_rows: add rows to a message file, keeping the earliest row of each path

[POS]
Disk form of the file snapshot observer's store; the observer converts between rows and its snapshots.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import NotRequired, TypedDict

SNAPSHOTS_DIR_NAME: str = ".myrm/snapshots"

# A merge reads the file and replaces it, so two merges that overlap would each put back only their own rows. One lock
# serves every message file: a turn writes a few rows, and the write runs off the event loop.
_write_lock = threading.Lock()


class SnapshotRow(TypedDict):
    path: str
    operation: str
    original_content: str | None
    timestamp: float
    skip_reason: NotRequired[str]


def session_dir(workspace_root: str, session_id: str) -> Path:
    return Path(workspace_root) / SNAPSHOTS_DIR_NAME / session_id


def message_file(workspace_root: str, session_id: str, message_id: str) -> Path:
    return session_dir(workspace_root, session_id) / f"{message_id}.json"


def read_rows(target: Path) -> list[SnapshotRow]:
    """The rows ``target`` holds; none when it is missing, damaged (the loader moves it aside) or not a list."""
    from myrm_agent_harness.agent.file_snapshot.sealed_io import verify_and_load_sealed

    is_valid, payload, _ = verify_and_load_sealed(target, True)
    return payload if is_valid and isinstance(payload, list) else []


def merge_rows(target: Path, rows: list[SnapshotRow]) -> None:
    """Add ``rows`` to ``target``, keeping the earliest row of each path, in the order the files were first changed.

    An undo restores a file to the text its first row holds; a later row of the same file only holds an intermediate
    state of the turn. Dropping it keeps the file as small as the set of files the turn touched, however often it
    edited each of them, and makes a row that is written twice a no-op.
    """
    from myrm_agent_harness.agent.file_snapshot.sealed_io import atomic_sealed_write

    with _write_lock:
        first: dict[str, SnapshotRow] = {}
        for row in sorted([*read_rows(target), *rows], key=lambda row: row["timestamp"]):
            first.setdefault(row["path"], row)
        atomic_sealed_write(target, list(first.values()))
