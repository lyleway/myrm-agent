"""Local file snapshot store implementation.

Provides workspace file versioning using file-copy snapshots with a JSON manifest.
Snapshots are stored in <state root>/file_snapshots/local/{workspace_hash}/{snapshot_id}/.

[INPUT]
- infra.data_dir::resolve_data_dir (POS: Single entry point for the Myrm state root; harness and server code derive every state path from it)
- .local_store_files::MAX_FILE_COUNT, resolve_workspace, scan_workspace, unchanged_since, changes_since, copy_back (POS: Blocking file work of the file-copy snapshot store: which workspace is admitted, the files a snapshot holds, what changed since, the copy back)

[OUTPUT]
LocalFileSnapshotStore: file-copy snapshot store whose copy loop and diff walk both
skip credential paths, so a snapshot never carries secrets out of the workspace.
A workspace that has not changed since the latest snapshot yields that snapshot instead of a copy, a workspace
it must not copy (missing, the filesystem root or home directory, too many files) is refused with ValueError, and the
file work of taking, restoring, diffing, listing, reading, deleting and cleaning up snapshots runs in a worker thread.

[POS]
Local filesystem-based file snapshot store. Copies the workspace excluding
configured directories, oversized files and credential paths.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from myrm_agent_harness.infra.data_dir import resolve_data_dir
from myrm_agent_harness.utils.logger_utils import get_agent_logger

from .local_store_files import (
    MAX_FILE_COUNT,
    RecordedFile,
    changes_since,
    copy_back,
    resolve_workspace,
    scan_workspace,
    unchanged_since,
)
from .types import (
    FileDiff,
    FileSnapshotInfo,
    RestoreResult,
    SnapshotId,
    SnapshotTrigger,
)

logger = get_agent_logger(__name__)


def _default_local_snapshot_path() -> Path:
    """Resolve the local snapshot storage path under the Myrm state root."""
    return resolve_data_dir() / "file_snapshots" / "local"


def _workspace_hash(working_dir: str) -> str:
    """Deterministic per-workspace hash."""
    abs_path = str(Path(working_dir).expanduser().resolve())
    return hashlib.sha256(abs_path.encode()).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class _RestorePlan:
    """What a restore needs from a snapshot's manifest."""

    files_dir: Path
    working_dir: str
    recorded_files: list[str]


class LocalFileSnapshotStore:
    """Local filesystem-based file snapshot store.

    Snapshots are stored as file copies with a JSON manifest.
    Storage layout:
        <state root>/file_snapshots/local/{workspace_hash}/
            {snapshot_id}/
                manifest.json  — file list + metadata
                files/         — copied files preserving directory structure
    """

    def __init__(self, storage_path: Path | None = None) -> None:
        self._storage_path = storage_path or _default_local_snapshot_path()
        self._storage_path.mkdir(parents=True, exist_ok=True)

    def _workspace_dir(self, working_dir: str) -> Path:
        return self._storage_path / _workspace_hash(working_dir)

    def _snapshot_dir(self, working_dir: str, snapshot_id: SnapshotId) -> Path:
        return self._workspace_dir(working_dir) / snapshot_id

    async def take_snapshot(
        self,
        working_dir: str,
        trigger: SnapshotTrigger,
        description: str = "",
        metadata: dict[str, object] | None = None,
    ) -> SnapshotId:
        """Take a snapshot of the current workspace state.

        A workspace that has not changed since the latest snapshot is not copied again: that snapshot is returned.

        Raises:
            ValueError: The workspace is missing, is the filesystem root or the home directory, or holds more than
                ``MAX_FILE_COUNT`` files.
        """
        return await asyncio.to_thread(self._take_snapshot_blocking, working_dir, trigger, description, metadata)

    def _take_snapshot_blocking(
        self,
        working_dir: str,
        trigger: SnapshotTrigger,
        description: str,
        metadata: dict[str, object] | None,
    ) -> SnapshotId:
        # Taken before the scan: a file written after this instant never reads as already captured.
        created_at = time.time()
        workspace = resolve_workspace(working_dir)
        current = scan_workspace(workspace, MAX_FILE_COUNT)
        latest = self._latest_snapshot(working_dir)
        if latest is not None and unchanged_since(current, latest[1]):
            logger.debug("No changes since snapshot %s for %s, skipping", latest[0], working_dir)
            return latest[0]

        snapshot_id = f"fs_{uuid.uuid4().hex[:12]}_{int(created_at)}"
        snap_dir = self._snapshot_dir(working_dir, snapshot_id)
        files_dir = snap_dir / "files"
        files_dir.mkdir(parents=True, exist_ok=True)
        try:
            # The manifest keeps the size, mtime and ctime the scan saw: a write after the scan then shows as a change.
            copied: dict[str, RecordedFile] = {}
            for rel_path, state in current.items():
                dst = files_dir / rel_path
                dst.parent.mkdir(parents=True, exist_ok=True)
                try:
                    shutil.copy2(workspace / rel_path, dst)
                except OSError as e:
                    logger.debug("Skipping file %s: %s", rel_path, e)
                    continue
                copied[rel_path] = RecordedFile(size=state.size, mtime=state.mtime, ctime_ns=state.ctime_ns)

            manifest: dict[str, object] = {
                "snapshot_id": snapshot_id,
                "working_dir": str(workspace),
                "trigger": trigger.value,
                "created_at": created_at,
                "description": description,
                "files": copied,
                "file_count": len(copied),
            }
            if metadata:
                manifest["metadata"] = metadata
            with open(snap_dir / "manifest.json", "w", encoding="utf-8") as f:
                json.dump(manifest, f, indent=2, ensure_ascii=False)

            logger.info(
                "Snapshot %s created (trigger=%s, files=%d)",
                snapshot_id,
                trigger.value,
                len(copied),
            )

            # Auto-cleanup old snapshots
            self._cleanup_blocking(working_dir)

            return snapshot_id

        except Exception as e:
            # Cleanup partial snapshot
            shutil.rmtree(snap_dir, ignore_errors=True)
            logger.error("Failed to create snapshot: %s", e)
            raise

    def _latest_snapshot(self, working_dir: str) -> tuple[SnapshotId, dict[str, object]] | None:
        """The newest complete snapshot of the workspace with its manifest; None when there is none or it is unreadable."""
        try:
            candidates = (d / "manifest.json" for d in self._workspace_dir(working_dir).iterdir())
            manifests = [path for path in candidates if path.is_file()]
            if not manifests:
                return None
            # The manifest is the last file a snapshot writes, so its mtime orders the snapshots by completion.
            newest = max(manifests, key=lambda path: path.stat().st_mtime_ns)
            manifest = json.loads(newest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return (newest.parent.name, manifest) if isinstance(manifest, dict) else None

    def _load_restore_plan(self, snapshot_id: SnapshotId) -> _RestorePlan | str:
        """What restoring ``snapshot_id`` copies back and from where, or the reason there is nothing to restore from."""
        snap_dir = self._find_snapshot_dir(snapshot_id)
        if not snap_dir:
            return f"Snapshot not found: {snapshot_id}"

        manifest_path = snap_dir / "manifest.json"
        if not manifest_path.exists():
            return f"Snapshot manifest missing: {snapshot_id}"

        with open(manifest_path, encoding="utf-8") as f:
            manifest = json.load(f)
        return _RestorePlan(snap_dir / "files", manifest["working_dir"], list(manifest["files"]))

    async def restore(
        self,
        snapshot_id: SnapshotId,
        files: list[str] | None = None,
    ) -> RestoreResult:
        """Restore workspace to a snapshot state.

        Takes a pre-rollback snapshot before restoring; a workspace that cannot be snapshotted (deleted, or grown
        past the file limit) is restored without one.
        """
        plan = await asyncio.to_thread(self._load_restore_plan, snapshot_id)
        if isinstance(plan, str):
            return RestoreResult(success=False, snapshot_id=snapshot_id, files_restored=0, error=plan)

        # Take pre-rollback snapshot (empty description: the PRE_ROLLBACK
        # trigger already conveys its meaning in the UI; no internal IDs here)
        pre_rollback_id: SnapshotId | None = None
        try:
            pre_rollback_id = await self.take_snapshot(
                plan.working_dir,
                SnapshotTrigger.PRE_ROLLBACK,
                description="",
            )
        except ValueError as e:
            logger.warning("Restoring %s without a pre-rollback snapshot: %s", snapshot_id, e)

        wanted = set(files) if files else None
        paths = [rel_path for rel_path in plan.recorded_files if wanted is None or rel_path in wanted]
        restored, error = await asyncio.to_thread(copy_back, plan.files_dir, plan.working_dir, paths)
        if error is not None:
            logger.error("Failed to restore snapshot %s: %s", snapshot_id, error)
            return RestoreResult(
                success=False,
                snapshot_id=snapshot_id,
                files_restored=restored,
                pre_rollback_snapshot_id=pre_rollback_id,
                error=error,
            )

        logger.info(
            "Restored %d files from snapshot %s (pre-rollback=%s)",
            restored,
            snapshot_id,
            pre_rollback_id,
        )
        return RestoreResult(
            success=True,
            snapshot_id=snapshot_id,
            files_restored=restored,
            pre_rollback_snapshot_id=pre_rollback_id,
        )

    async def diff(self, snapshot_id: SnapshotId) -> FileDiff:
        """Compare a snapshot with current workspace state."""
        return await asyncio.to_thread(self._diff_blocking, snapshot_id)

    def _diff_blocking(self, snapshot_id: SnapshotId) -> FileDiff:
        snap_dir = self._find_snapshot_dir(snapshot_id)
        if not snap_dir:
            return FileDiff(snapshot_id=snapshot_id)

        manifest_path = snap_dir / "manifest.json"
        if not manifest_path.exists():
            return FileDiff(snapshot_id=snapshot_id)

        with open(manifest_path, encoding="utf-8") as f:
            manifest = json.load(f)

        changes = changes_since(Path(manifest["working_dir"]), manifest["files"])
        return FileDiff(snapshot_id=snapshot_id, changes=changes, total_changes=len(changes))

    async def list_snapshots(
        self,
        working_dir: str,
        limit: int = 20,
    ) -> list[FileSnapshotInfo]:
        """List snapshots for a workspace, newest first."""
        return await asyncio.to_thread(self._list_snapshots_blocking, working_dir, limit)

    def _list_snapshots_blocking(self, working_dir: str, limit: int) -> list[FileSnapshotInfo]:
        ws_dir = self._workspace_dir(working_dir)
        if not ws_dir.exists():
            return []

        snapshots = [info for snap_dir in ws_dir.iterdir() if (info := self._read_info(snap_dir)) is not None]
        snapshots.sort(key=lambda s: s.created_at, reverse=True)
        return snapshots[:limit]

    async def get_snapshot_info(self, snapshot_id: SnapshotId) -> FileSnapshotInfo | None:
        """What was recorded with one snapshot; None when it is unknown or its manifest is unreadable."""
        return await asyncio.to_thread(self._get_snapshot_info_blocking, snapshot_id)

    def _get_snapshot_info_blocking(self, snapshot_id: SnapshotId) -> FileSnapshotInfo | None:
        snap_dir = self._find_snapshot_dir(snapshot_id)
        return self._read_info(snap_dir) if snap_dir else None

    @staticmethod
    def _read_info(snap_dir: Path) -> FileSnapshotInfo | None:
        """The snapshot a directory holds; None when it holds no manifest or an unreadable one."""
        manifest_path = snap_dir / "manifest.json"
        if not snap_dir.is_dir() or not manifest_path.exists():
            return None
        try:
            with open(manifest_path, encoding="utf-8") as f:
                manifest = json.load(f)
            return FileSnapshotInfo(
                snapshot_id=manifest["snapshot_id"],
                working_dir=manifest["working_dir"],
                trigger=SnapshotTrigger.from_stored(manifest["trigger"]),
                created_at=manifest["created_at"],
                file_count=manifest.get("file_count", 0),
                description=manifest.get("description", ""),
                metadata=manifest.get("metadata", {}),
            )
        except Exception as e:
            logger.warning("Failed to read snapshot manifest %s: %s", snap_dir, e)
            return None

    async def delete_snapshot(self, snapshot_id: SnapshotId) -> bool:
        """Delete a specific snapshot."""
        return await asyncio.to_thread(self._delete_snapshot_blocking, snapshot_id)

    def _delete_snapshot_blocking(self, snapshot_id: SnapshotId) -> bool:
        snap_dir = self._find_snapshot_dir(snapshot_id)
        if not snap_dir:
            return False
        shutil.rmtree(snap_dir, ignore_errors=True)
        logger.info("Deleted snapshot %s", snapshot_id)
        return True

    async def cleanup(
        self,
        working_dir: str,
        max_snapshots: int = 20,
    ) -> int:
        """Cleanup old snapshots, keeping the most recent."""
        return await asyncio.to_thread(self._cleanup_blocking, working_dir, max_snapshots)

    def _cleanup_blocking(self, working_dir: str, max_snapshots: int = 20) -> int:
        snapshots = self._list_snapshots_blocking(working_dir, limit=1000)
        if len(snapshots) <= max_snapshots:
            return 0

        to_delete = snapshots[max_snapshots:]
        deleted = 0
        for snap in to_delete:
            if self._delete_snapshot_blocking(snap.snapshot_id):
                deleted += 1

        if deleted > 0:
            logger.info("Cleaned up %d old snapshots for %s", deleted, working_dir)
        return deleted

    def _find_snapshot_dir(self, snapshot_id: SnapshotId) -> Path | None:
        """Find snapshot directory by ID across all workspaces."""
        for ws_hash_dir in self._storage_path.iterdir():
            if not ws_hash_dir.is_dir():
                continue
            snap_dir = ws_hash_dir / snapshot_id
            if snap_dir.exists():
                return snap_dir
        return None
