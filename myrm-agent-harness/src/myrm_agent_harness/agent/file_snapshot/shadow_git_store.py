"""Shadow Git snapshot store — workspace versioning via an isolated bare repo.

All git operations use GIT_DIR + GIT_WORK_TREE + GIT_INDEX_FILE environment variables to isolate the shadow
store from the user's repository. The user's .git, .gitignore, and git config are never touched.

Storage layout (single shared store, git objects deduplicated across projects):

    <state root>/file_snapshots/
        store/                          — shared bare-ish git repo
            HEAD, config, objects/      — standard git internals (shared)
            refs/myrm/<hash16>          — per-project branch tip
            indexes/<hash16>            — per-project git index
            projects/<hash16>.json      — {workdir, created_at, last_touch}
            info/exclude                — default excludes (shared)
            shallow                     — snapshots a cleanup made roots of their chain

[INPUT]
- shadow_git_maintenance::ShadowGitMaintenance (POS: Maintenance mixin for first-use setup, pruning, project lookup and index cleanup.)
- shadow_git_history::ShadowGitHistory (POS: Chain operations of the shadow git store: list, delete newest, cleanup.)
- shadow_git_format::format_commit_message, is_commit_id, parse_changes, project_hash (POS: Pure text functions of the shadow git store: identifiers, commit message, diff output.)
- workspace_admission::resolve_workspace, require_within_file_limit (POS: Admission rules of the file snapshot subsystem: the directories, the file size and the file count a snapshot is limited to, and why a workspace is refused.)
- infra.data_dir::resolve_data_dir (POS: Single entry point for the Myrm state root; harness and server code derive every state path from it)

[OUTPUT]
ShadowGitSnapshotStore: Shadow Git-backed file snapshot store with env-variable isolation. ``take_snapshot`` raises
    ``WorkspaceRefusedError`` for a workspace the admission rules refuse, and stages the workspace with
    ``git add --all --ignore-errors``, so a file git cannot read or a nested repository without a commit costs its own
    entry, not the snapshot.
GitCommandError: a git command that exited non-zero, with its exit code.

[POS]
Shadow Git file snapshot store using an isolated bare repo with env-variable
isolation (GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE, GIT_CONFIG_GLOBAL).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import time
from pathlib import Path

from myrm_agent_harness.infra.data_dir import resolve_data_dir
from myrm_agent_harness.utils.logger_utils import get_agent_logger

from . import workspace_admission
from .shadow_git_format import format_commit_message, is_commit_id, parse_changes, project_hash
from .shadow_git_history import ShadowGitHistory
from .shadow_git_maintenance import ShadowGitMaintenance
from .types import (
    FileDiff,
    RestoreResult,
    SnapshotId,
    SnapshotTrigger,
)

logger = get_agent_logger(__name__)

_REFS_PREFIX = "refs/myrm"
_INDEXES_DIR = "indexes"
_PROJECTS_DIR = "projects"

# ``git add --ignore-errors`` exits 1 when it left out an entry it could not read and 128 for every other failure.
_STAGED_WITH_SKIPS = 1


class GitCommandError(RuntimeError):
    """A git command that exited non-zero; ``returncode`` is its exit code."""

    def __init__(self, command: tuple[str, ...], returncode: int, stderr: str) -> None:
        super().__init__(f"Command {' '.join(command)} failed (rc={returncode}): {stderr}")
        self.returncode = returncode


def _safe_path(base: Path, user_input: str) -> Path:
    """Resolve user input against base, preventing path traversal via canonical guard."""
    from myrm_agent_harness.core.security.path import is_within_boundary

    resolved = (base / user_input).resolve()
    if not is_within_boundary(resolved, base):
        raise ValueError(f"Path traversal detected: {user_input}")
    return resolved


def _default_store_path() -> Path:
    return resolve_data_dir() / "file_snapshots"


class ShadowGitSnapshotStore(ShadowGitHistory, ShadowGitMaintenance):
    """Shadow Git-backed file snapshot store.

    Uses a single shared bare repo with per-project refs and indexes
    for content deduplication and complete isolation from user repos.
    """

    def __init__(self, store_path: Path | None = None) -> None:
        self._store_path = store_path or _default_store_path()
        self._git_dir = self._store_path / "store"
        self._refs_prefix = _REFS_PREFIX
        self._projects_dir = _PROJECTS_DIR
        self._indexes_dir = _INDEXES_DIR
        self._initialized = False
        self._init_lock = asyncio.Lock()
        self._shallow_lock = asyncio.Lock()

    def _project_ref(self, proj_hash: str) -> str:
        return f"{_REFS_PREFIX}/{proj_hash}"

    def _project_index(self, proj_hash: str) -> Path:
        return self._git_dir / _INDEXES_DIR / proj_hash

    def _project_meta_path(self, proj_hash: str) -> Path:
        return self._git_dir / _PROJECTS_DIR / f"{proj_hash}.json"

    def _git_env(self, working_dir: str, proj_hash: str) -> dict[str, str]:
        """Build an isolated git environment."""
        env = os.environ.copy()
        env["GIT_DIR"] = str(self._git_dir)
        env["GIT_WORK_TREE"] = str(Path(working_dir).resolve())
        env["GIT_INDEX_FILE"] = str(self._project_index(proj_hash))
        env["GIT_CONFIG_GLOBAL"] = os.devnull
        env["GIT_CONFIG_SYSTEM"] = os.devnull
        env.pop("GIT_AUTHOR_NAME", None)
        env.pop("GIT_AUTHOR_EMAIL", None)
        env.pop("GIT_COMMITTER_NAME", None)
        env.pop("GIT_COMMITTER_EMAIL", None)
        return env

    async def _git_in_store(self, *args: str) -> str:
        return await self._run_cmd("git", *args, env=self._bare_env())

    async def _run_cmd(
        self,
        *args: str,
        env: dict[str, str] | None = None,
        stdin_data: bytes | None = None,
    ) -> str:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.PIPE if stdin_data else asyncio.subprocess.DEVNULL,
            env=env,
        )
        stdout, stderr = await proc.communicate(input=stdin_data)
        if returncode := proc.returncode:
            raise GitCommandError(args, returncode, stderr.decode().strip())
        return stdout.decode().strip()

    def _touch_project(self, proj_hash: str, working_dir: str) -> None:
        """Update project metadata (last_touch, workdir)."""
        meta_path = self._project_meta_path(proj_hash)
        now = time.time()
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text())
                meta["last_touch"] = now
            except (json.JSONDecodeError, KeyError):
                meta = {"workdir": working_dir, "created_at": now, "last_touch": now}
        else:
            meta = {"workdir": working_dir, "created_at": now, "last_touch": now}
        meta_path.write_text(json.dumps(meta, indent=2))

    async def _stage_workspace(self, env: dict[str, str], working_dir: str) -> None:
        """Stage the workspace into the project's index, leaving out the entries git cannot read.

        An unreadable file or a nested repository without a commit stops a plain ``git add --all`` with exit 128 and
        stages nothing. With ``--ignore-errors`` git stages every entry it can and exits 1 for the ones it left out,
        which is the only case that code stands for, so it reads as a snapshot without them; any other failure (a
        locked index, a full disk) is raised.
        """
        try:
            await self._run_cmd("git", "add", "--all", "--ignore-errors", env=env)
        except GitCommandError as e:
            if e.returncode != _STAGED_WITH_SKIPS:
                raise
            logger.info("Staged %s without the entries git could not read", working_dir)

    # ------------------------------------------------------------------
    # FileSnapshotProtocol implementation
    # ------------------------------------------------------------------

    async def take_snapshot(
        self,
        working_dir: str,
        trigger: SnapshotTrigger,
        description: str = "",
        metadata: dict[str, object] | None = None,
    ) -> SnapshotId:
        """Take a snapshot of the current workspace state.

        Raises:
            WorkspaceRefusedError: The workspace is missing, is the filesystem root or the home directory, or holds more
                than ``MAX_FILE_COUNT`` files.
        """
        wp = workspace_admission.resolve_workspace(working_dir)
        await asyncio.to_thread(workspace_admission.require_within_file_limit, wp)
        await self._ensure_initialized()

        proj_hash = project_hash(str(wp))
        env = self._git_env(str(wp), proj_hash)
        ref = self._project_ref(proj_hash)

        await self._stage_workspace(env, working_dir)
        await self.drop_unstorable_from_index(env, wp)

        parent: str | None = None
        with contextlib.suppress(RuntimeError):
            parent = await self._run_cmd("git", "rev-parse", "--verify", ref, env=env)

        # Skip if no files changed since last snapshot (avoids redundant commits)
        if parent:
            try:
                await self._run_cmd("git", "diff-index", "--cached", "--quiet", parent, env=env)
                logger.debug("No changes since last snapshot for %s, skipping", working_dir)
                return parent
            except RuntimeError:
                pass  # diff-index returns non-zero when changes exist

        tree_hash = await self._run_cmd("git", "write-tree", env=env)
        commit_msg = format_commit_message(trigger, description, wp, time.time(), metadata)
        parent_args = ["-p", parent] if parent else []

        commit_hash = await self._run_cmd(
            "git",
            "commit-tree",
            tree_hash,
            *parent_args,
            env=env,
            stdin_data=commit_msg.encode(),
        )

        # CAS: pass old value to prevent concurrent overwrites
        update_args = ["git", "update-ref", ref, commit_hash]
        if parent:
            update_args.append(parent)
        await self._run_cmd(*update_args, env=env)
        self._touch_project(proj_hash, str(wp))
        logger.info(
            "Shadow-git snapshot %s for %s (trigger=%s)",
            commit_hash[:12],
            working_dir,
            trigger.value,
        )

        await self.maybe_prune()
        return commit_hash

    async def restore(
        self,
        snapshot_id: SnapshotId,
        files: list[str] | None = None,
    ) -> RestoreResult:
        """Restore workspace to a snapshot state."""
        await self._ensure_initialized()

        if not is_commit_id(snapshot_id):
            return RestoreResult(
                success=False,
                snapshot_id=snapshot_id,
                files_restored=0,
                error="Invalid snapshot ID",
            )

        proj_hash, working_dir = await self.find_project_for_commit(snapshot_id)
        if not proj_hash or not working_dir:
            return RestoreResult(
                success=False,
                snapshot_id=snapshot_id,
                files_restored=0,
                error="Snapshot not found",
            )

        wp = Path(working_dir)
        if not wp.exists():
            return RestoreResult(
                success=False,
                snapshot_id=snapshot_id,
                files_restored=0,
                error=f"Workspace no longer exists: {working_dir}",
            )

        pre_rollback_id: str | None = None
        try:
            pre_rollback_id = await self.take_snapshot(
                working_dir,
                SnapshotTrigger.PRE_ROLLBACK,
                # Empty description: the PRE_ROLLBACK trigger label and timestamp are
                # enough for users to identify the snapshot.
            )
        except Exception as e:
            logger.warning("Failed to create pre-rollback snapshot: %s", e)

        env = self._git_env(working_dir, proj_hash)

        try:
            if files:
                for f in files:
                    safe = _safe_path(wp, f)
                    rel = str(safe.relative_to(wp))
                    await self._run_cmd("git", "checkout", snapshot_id, "--", rel, env=env)
                restored = len(files)
            else:
                await self._run_cmd("git", "read-tree", snapshot_id, env=env)
                await self._run_cmd("git", "checkout-index", "--all", "--force", env=env)
                ls_output = await self._run_cmd("git", "ls-tree", "-r", "--name-only", snapshot_id, env=env)
                restored = len(ls_output.splitlines())

            return RestoreResult(
                success=True,
                snapshot_id=snapshot_id,
                files_restored=restored,
                pre_rollback_snapshot_id=pre_rollback_id,
            )
        except Exception as e:
            logger.error("Restore failed for %s: %s", snapshot_id, e)
            return RestoreResult(
                success=False,
                snapshot_id=snapshot_id,
                files_restored=0,
                pre_rollback_snapshot_id=pre_rollback_id,
                error=str(e),
            )

    async def diff(self, snapshot_id: SnapshotId) -> FileDiff:
        """Compare a snapshot with current workspace state."""
        await self._ensure_initialized()

        if not is_commit_id(snapshot_id):
            return FileDiff(snapshot_id=snapshot_id)

        proj_hash, working_dir = await self.find_project_for_commit(snapshot_id)
        if not proj_hash or not working_dir:
            return FileDiff(snapshot_id=snapshot_id)

        env = self._git_env(working_dir, proj_hash)

        try:
            await self._stage_workspace(env, working_dir)
            current_tree = await self._run_cmd("git", "write-tree", env=env)
            name_status = await self._run_cmd(
                "git", "diff-tree", "-r", "--name-status", snapshot_id, current_tree, env=env
            )
            numstat = await self._run_cmd("git", "diff-tree", "-r", "--numstat", snapshot_id, current_tree, env=env)
        except RuntimeError as e:
            logger.warning("Diff failed: %s", e)
            return FileDiff(snapshot_id=snapshot_id)

        changes = parse_changes(name_status, numstat, Path(working_dir))
        return FileDiff(snapshot_id=snapshot_id, changes=changes, total_changes=len(changes))
