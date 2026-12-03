"""File revert service — undo AI file changes of a message or of a whole session.

Reads snapshots from SnapshotStore and restores files to their pre-modification
state. Integrates with FileIntegrityGuard (hash update) and the artifact trail (revert record).

[INPUT]
- agent.context_management.tracking.artifact_tracker::ArtifactAction, get_artifact_tracker (POS: artifact trail tracker; ArtifactAction names the file operation: created, modified, deleted or read)
- core.security.path.typed_path::spelled_path (POS: The one definition of which file a tool opens for the text it was given)
- toolkits.code_execution.executors.base::CodeExecutor (POS: Code executor base classes.; type only)
- toolkits.code_execution.utils.workspace_path::WorkspacePathResolver (POS: Workspace path resolver with intelligent auto-detection.)

[OUTPUT]
- RevertResult: Restores files to pre-AI-edit state.
- FileChange: class — File change descriptor (revertible + skip_reason).
- RevertService: Restores files to pre-AI-edit state.
- baseline_snapshots: the first snapshot of each file, i.e. the state an undo returns to (shared by the revert and the review diff)
- resolve_snapshot_path: the file a snapshot's path names, read as the file tools open it (shared by the revert and the review diff)

[POS]
File revert service — undo AI file changes of a message or of a whole session.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .core.file_integrity_guard import get_file_integrity_guard
from .observers.snapshot_observer import FileSnapshot, SnapshotOp, SnapshotStore

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.code_execution.executors.base import CodeExecutor

logger = logging.getLogger(__name__)

_cleanup_tasks: set[asyncio.Task[None]] = set()


@dataclass(frozen=True, slots=True)
class RevertResult:
    reverted_files: list[str]
    warnings: list[str]
    skipped_files: list[str]


@dataclass(frozen=True, slots=True)
class FileChange:
    path: str
    operation: str
    has_original: bool
    timestamp: float
    revertible: bool = True
    skip_reason: str | None = None


def _snapshot_to_change(snap: FileSnapshot) -> FileChange:
    return FileChange(
        path=snap.path,
        operation=snap.operation.value,
        has_original=snap.original_content is not None,
        timestamp=snap.timestamp,
        revertible=snap.revertible,
        skip_reason=snap.skip_reason.value if snap.skip_reason is not None else None,
    )


def baseline_snapshots(snapshots: Iterable[FileSnapshot]) -> list[FileSnapshot]:
    """The first snapshot of each file, in the order the files were first changed.

    A turn can write one file many times (create it, then edit it twice). The first snapshot holds the file as it was
    before the turn touched it, which is the state an undo returns to; a later snapshot only holds an intermediate
    state of the turn. The file is the identity, not the path text: one file can be typed as ``a.txt``,
    ``/workspace/a.txt`` and its absolute path.

    ``snapshots`` must be in the order the changes were made.
    """
    first: dict[str, FileSnapshot] = {}
    for snap in snapshots:
        first.setdefault(os.path.normcase(os.path.realpath(resolve_snapshot_path(snap.path))), snap)
    return list(first.values())


class RevertService:
    """Restores files to pre-AI-edit state."""

    @staticmethod
    async def get_message_changes(session_id: str, message_id: str) -> list[FileChange]:
        """One change per file the message touched, as the file stood before the message first changed it."""
        snapshots = SnapshotStore.get().get_message_snapshots(session_id, message_id)
        return [_snapshot_to_change(s) for s in baseline_snapshots(snapshots)]

    @staticmethod
    async def get_session_changes(session_id: str) -> dict[str, list[FileChange]]:
        """The changes of every message of the session, one change per file within a message."""
        session_snaps = SnapshotStore.get().get_session_snapshots(session_id)
        return {
            msg_id: [_snapshot_to_change(s) for s in baseline_snapshots(snapshots)]
            for msg_id, snapshots in session_snaps.items()
        }

    @staticmethod
    async def revert_message(session_id: str, message_id: str, executor: CodeExecutor | None = None) -> RevertResult:
        """Restore every file a message changed to the state before the message first changed it."""
        store = SnapshotStore.get()
        snapshots = store.get_message_snapshots(session_id, message_id)

        if not snapshots:
            return RevertResult(reverted_files=[], warnings=["No snapshots found for this message"], skipped_files=[])

        files = baseline_snapshots(snapshots)
        if not any(s.revertible for s in files):
            return RevertResult(
                reverted_files=[],
                warnings=["File changes cannot be reverted automatically"],
                skipped_files=[s.path for s in files],
            )

        result = await _revert_files(files, executor, session_id)
        store.remove_message(session_id, message_id)
        _schedule_disk_cleanup(store, "message", session_id, message_id)
        return result

    @staticmethod
    async def revert_session(session_id: str, executor: CodeExecutor | None = None) -> RevertResult:
        """Restore every file the session changed to the state before the session first changed it."""
        store = SnapshotStore.get()
        # Messages loaded from disk arrive in file-name order, not in the order they ran, so the timestamps decide
        # which snapshot of a file is the first.
        changes_in_order = sorted(
            (snap for snapshots in store.get_session_snapshots(session_id).values() for snap in snapshots),
            key=lambda snap: snap.timestamp,
        )

        result = await _revert_files(baseline_snapshots(changes_in_order), executor, session_id)
        store.clear_session(session_id)
        _schedule_disk_cleanup(store, "session", session_id)
        return result


@dataclass(frozen=True, slots=True)
class _SingleRevertResult:
    success: bool
    warning: str | None = None


async def _revert_files(files: list[FileSnapshot], executor: CodeExecutor | None, session_id: str) -> RevertResult:
    """Restore each file to its baseline snapshot; a file whose baseline was not stored is left as it is."""
    reverted: list[str] = []
    warnings: list[str] = []
    skipped: list[str] = []
    for snap in files:
        if not snap.revertible:
            skipped.append(snap.path)
            continue
        outcome = await _revert_single(snap, executor, session_id)
        if outcome.success:
            reverted.append(snap.path)
        elif outcome.warning:
            warnings.append(outcome.warning)
            skipped.append(snap.path)
    return RevertResult(reverted_files=reverted, warnings=warnings, skipped_files=skipped)


async def _revert_single(snap: FileSnapshot, executor: CodeExecutor | None, session_id: str) -> _SingleRevertResult:
    """Restore the file of one revertible snapshot of ``session_id``."""
    try:
        path = resolve_snapshot_path(snap.path)

        if snap.operation == SnapshotOp.CREATE:
            if path.is_file():
                path.unlink()
                logger.info("Reverted (deleted created file): %s", snap.path)
            _record_revert(snap.path, session_id, file_removed=True)
            return _SingleRevertResult(success=True)

        if snap.original_content is None:
            return _SingleRevertResult(success=False, warning=f"No original content for {snap.path}")

        if not path.exists():
            return _SingleRevertResult(success=False, warning=f"File no longer exists: {snap.path}. Cannot revert.")

        # Bytes in both directions: text mode rewrites line endings (it writes "\n" as "\r\n" on Windows), so a CRLF
        # file would not compare equal to its snapshot and would not come back byte-for-byte.
        current_content = path.read_bytes().decode("utf-8")
        if current_content == snap.original_content:
            return _SingleRevertResult(success=True)

        path.write_bytes(snap.original_content.encode("utf-8"))

        guard = get_file_integrity_guard(executor)
        if guard is not None:
            guard.record_write(snap.path, snap.original_content)

        _record_revert(snap.path, session_id, file_removed=False)

        logger.info("Reverted file: %s", snap.path)
        return _SingleRevertResult(success=True)

    except UnicodeDecodeError:
        logger.warning("Cannot read %s as UTF-8 text; skipping revert", snap.path)
        return _SingleRevertResult(success=False, warning=f"Cannot revert {snap.path}: file is not UTF-8 text")
    except OSError as e:
        logger.error("I/O error reverting %s: %s", snap.path, e)
        return _SingleRevertResult(success=False, warning=f"I/O error reverting {snap.path}")


def resolve_snapshot_path(snap_path: str) -> Path:
    """The file a snapshot's path names: the one the file tools opened for that text.

    A snapshot keeps the path as the tool call spelled it: absolute, the container alias
    (``/workspace/...``), ``~/...`` or relative to the workspace. ``spelled_path`` is the single reading of such a
    text, read against the workspace root bound to the request (else the resolved default), so a revert or a review
    acts on the file the tool wrote and never on a same-named file below the server's working directory.
    """
    from myrm_agent_harness.core.security.path import spelled_path
    from myrm_agent_harness.toolkits.code_execution.utils.workspace_path import (
        WorkspacePathResolver,
        WorkspaceResolutionError,
    )

    try:
        workspace_root: str | None = str(WorkspacePathResolver.resolve_workspace_root())
    except WorkspaceResolutionError:
        logger.warning("No workspace root to read the snapshot path %s against", snap_path)
        workspace_root = None
    return Path(spelled_path(snap_path, workspace_root))


def _record_revert(path: str, session_id: str, *, file_removed: bool) -> None:
    """Record a reverted file in the artifact trail of ``session_id``, so a later summary shows the file as the user left it.

    A file the revert removed is a deletion. A file it restored still exists, so it stays a modification that the
    user undid: recording it as deleted would tell the model a file is gone when it is there.

    A revert runs from an API request, outside any agent turn, so the session to update is the one it is for, not the
    chat bound to the caller. A session that has no trail has nothing to correct.
    """
    from myrm_agent_harness.agent.context_management.tracking.artifact_tracker import (
        ArtifactAction,
        get_artifact_tracker,
    )

    tracker = get_artifact_tracker(session_id)
    if tracker is not None:
        action = ArtifactAction.DELETED if file_removed else ArtifactAction.MODIFIED
        tracker.record(path, action, description="Reverted by user")


def _schedule_disk_cleanup(store: SnapshotStore, scope: str, session_id: str, message_id: str | None = None) -> None:
    """Fire-and-forget disk cleanup after revert, in the workspace root snapshots were persisted to."""
    from myrm_agent_harness.toolkits.code_execution.utils.workspace_path import WorkspacePathResolver

    workspace_root = str(WorkspacePathResolver.resolve_workspace_root())
    try:
        loop = asyncio.get_running_loop()
        if scope == "message" and message_id:
            task = loop.create_task(store.remove_persisted_message(workspace_root, session_id, message_id))
        else:
            task = loop.create_task(store.clear_persisted_session(workspace_root, session_id))
        _cleanup_tasks.add(task)
        task.add_done_callback(_cleanup_tasks.discard)
    except RuntimeError:
        pass
