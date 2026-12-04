"""Reading and trimming a project's chain of restore points in the shadow git store.

[INPUT]
- .shadow_git_format::is_commit_id, parse_commit_message, project_hash (POS: Pure text functions of the shadow git store: identifiers, commit message, diff output.)
- infra.atomic_write::async_atomic_write (POS: Atomic file write with crash-consistency guarantee.)
- .types::FileSnapshotInfo, SnapshotId (POS: Data types for file snapshot operations.)

[OUTPUT]
ShadowGitHistory: mixin with ``list_snapshots``, ``delete_snapshot`` and ``cleanup``, the operations on the commit chain
    behind one project's ref. ``cleanup`` cuts the chain through the store's ``shallow`` file, so a later ``git gc``
    frees what it cut off.

[POS]
Chain operations of the shadow git store, split from the snapshot-taking half to keep both halves small. The host class
provides the git plumbing declared below.
"""

from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path
from typing import TYPE_CHECKING

from myrm_agent_harness.infra.atomic_write import async_atomic_write
from myrm_agent_harness.utils.logger_utils import get_agent_logger

from .shadow_git_format import is_commit_id, parse_commit_message, project_hash
from .types import FileSnapshotInfo, SnapshotId

logger = get_agent_logger(__name__)

_MAX_SNAPSHOTS_PER_PROJECT = 50


class ShadowGitHistory:
    """The operations on a project's chain of restore points; mixed into the store that provides the git plumbing."""

    _shallow_lock: asyncio.Lock

    if TYPE_CHECKING:
        _git_dir: Path

        def _project_ref(self, proj_hash: str) -> str: ...

        def _git_env(self, working_dir: str, proj_hash: str) -> dict[str, str]: ...

        async def _run_cmd(
            self, *args: str, env: dict[str, str] | None = None, stdin_data: bytes | None = None
        ) -> str: ...

        async def _ensure_initialized(self) -> None: ...

        async def find_project_for_commit(self, commit_hash: str) -> tuple[str | None, str | None]: ...

    async def list_snapshots(
        self,
        working_dir: str,
        limit: int = 20,
    ) -> list[FileSnapshotInfo]:
        """List snapshots for a workspace, newest first."""
        await self._ensure_initialized()

        proj_hash = project_hash(working_dir)
        ref = self._project_ref(proj_hash)
        env = self._git_env(working_dir, proj_hash)

        try:
            log_output = await self._run_cmd(
                "git",
                "log",
                ref,
                f"--max-count={limit}",
                "--format=%H%n%ct%n%B%n---END---",
                env=env,
            )
        except RuntimeError:
            return []

        snapshots: list[FileSnapshotInfo] = []
        for entry in log_output.split("---END---"):
            lines = entry.strip().splitlines()
            if len(lines) < 3:
                continue

            commit_hash = lines[0].strip()
            try:
                created_at = float(lines[1].strip())
            except ValueError:
                created_at = 0.0
            fields = parse_commit_message(lines[2:])

            file_count = 0
            with contextlib.suppress(RuntimeError):
                tree_output = await self._run_cmd("git", "ls-tree", "-r", "--name-only", commit_hash, env=env)
                file_count = len(tree_output.splitlines())

            snapshots.append(
                FileSnapshotInfo(
                    snapshot_id=commit_hash,
                    working_dir=working_dir,
                    trigger=fields.trigger,
                    created_at=created_at,
                    file_count=file_count,
                    description=fields.description,
                    metadata=fields.metadata,
                )
            )

        return snapshots

    async def delete_snapshot(self, snapshot_id: SnapshotId) -> bool:
        """Delete the newest snapshot of its project.

        Snapshots form a linear commit chain where intermediate nodes are
        immutable; they are managed via cleanup(). Only the ref head (the
        newest snapshot) can be removed so the chain stays valid.
        """
        await self._ensure_initialized()

        if not is_commit_id(snapshot_id):
            return False

        proj_hash, working_dir = await self.find_project_for_commit(snapshot_id)
        if not proj_hash or not working_dir:
            return False

        env = self._git_env(working_dir, proj_hash)
        ref = self._project_ref(proj_hash)

        try:
            head = (await self._run_cmd("git", "rev-parse", "--verify", ref, env=env)).strip()
        except RuntimeError:
            return False
        if head != snapshot_id:
            return False

        try:
            parent = (await self._run_cmd("git", "rev-parse", f"{snapshot_id}^", env=env)).strip()
        except RuntimeError:
            parent = None

        # CAS: pass the current head as old value so a concurrent take_snapshot
        # that moved the ref cannot be silently rolled back.
        try:
            if parent:
                await self._run_cmd("git", "update-ref", ref, parent, snapshot_id, env=env)
            else:
                await self._run_cmd("git", "update-ref", "-d", ref, snapshot_id, env=env)
        except RuntimeError:
            return False
        logger.info("Deleted snapshot %s for %s", snapshot_id[:12], working_dir)
        return True

    async def cleanup(
        self,
        working_dir: str,
        max_snapshots: int = _MAX_SNAPSHOTS_PER_PROJECT,
    ) -> int:
        """Cleanup old snapshots for a project, keeping the most recent.

        The Nth-newest snapshot becomes a shallow root: git treats its parents as absent, so the older snapshots leave
        the list and no ref reaches their objects any more. A graft (``git replace --graft``) would not do that: the
        old objects stay reachable through the original parent, and ``git gc`` frees nothing.
        """
        await self._ensure_initialized()

        snapshots = await self.list_snapshots(working_dir, limit=max_snapshots + 100)
        if len(snapshots) <= max_snapshots:
            return 0

        try:
            await self._cut_history_at(snapshots[max_snapshots - 1].snapshot_id)
        except OSError as e:
            logger.warning("Cleanup failed for %s: %s", working_dir, e)
            return 0
        deleted = len(snapshots) - max_snapshots
        logger.info("Pruned %d old snapshots for %s", deleted, working_dir)
        return deleted

    async def _cut_history_at(self, commit_id: str) -> None:
        """Add ``commit_id`` to the store's ``shallow`` file, which lists the commits git reads as having no parents.

        The file belongs to the whole store, one line for each project cut, so the read and the rewrite of one cleanup
        are not interleaved with another's, and the file is replaced as a whole.
        """
        shallow = self._git_dir / "shallow"
        async with self._shallow_lock:
            try:
                known = (await asyncio.to_thread(shallow.read_text)).split()
            except FileNotFoundError:
                known = []
            if commit_id not in known:
                await async_atomic_write(shallow, "".join(f"{entry}\n" for entry in (*known, commit_id)))
