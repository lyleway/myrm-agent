"""Shadow Git maintenance utilities — first-use setup, pruning, project lookup and index cleanup.

[INPUT]
- core.security.path::is_sensitive_file (POS: path security domain)
- .workspace_admission::EXCLUDED_DIRS, MAX_FILE_SIZE (POS: Admission rules of the file snapshot subsystem: the directories, the file size and the file count a snapshot is limited to, and why a workspace is refused)

[OUTPUT]
DEFAULT_EXCLUDES: Ignore rules written into the shared bare repo when it is created: the directories every snapshot
    skips, and the file patterns only the git store skips.
ShadowGitMaintenance: Mixin providing first-use creation of the shared bare repo
    (one initializer at a time), auto-prune, orphan detection and project-commit
    lookup. Its index cleanup drops credential paths alongside oversized files, so
    a staged worktree cannot commit a secret into the shadow repository. The
    per-file index check runs in a worker thread: it touches every file of the
    workspace, so on the event loop it would stall it for as long as a large
    workspace takes to read.

[POS]
Maintenance mixin for shadow Git snapshot stores. Handles first-use creation of
    the shared bare repo, auto-pruning of orphan projects, global size cap
    enforcement and the staged index's cleanup.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING

from myrm_agent_harness.core.security.path import is_sensitive_file
from myrm_agent_harness.utils.logger_utils import get_agent_logger

from .workspace_admission import EXCLUDED_DIRS, MAX_FILE_SIZE

logger = get_agent_logger(__name__)

_PRUNE_MARKER = ".last_prune"
_PRUNE_INTERVAL_S = 86400  # 24 hours
_MAX_TOTAL_SIZE_MB = 2048  # 2 GB global cap

# The directories come from the admission rules, so the git store skips what the file-copy store skips; the file
# patterns are the git store's own.
DEFAULT_EXCLUDES = "".join(f"{name}/\n" for name in sorted(EXCLUDED_DIRS)) + (
    ".DS_Store\nThumbs.db\n*.sqlite\n*.sqlite3\n*.db\n*.mp4\n*.mov\n*.avi\n*.zip\n*.tar.gz\n*.tar.bz2\n"
    "*.7z\n*.rar\n*.jar\n*.war\n*.pyc\n*.pyo\n*.log\n"
)


def _unstorable_paths(tracked: str, wp: Path) -> list[str]:
    """The staged paths a snapshot must not keep: credentials and files above ``MAX_FILE_SIZE``."""
    to_remove: list[str] = []
    for line in tracked.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if is_sensitive_file(stripped):
            to_remove.append(stripped)
            continue
        file_path = wp / stripped
        try:
            if file_path.exists() and file_path.stat().st_size > MAX_FILE_SIZE:
                to_remove.append(stripped)
        except OSError:
            continue
    return to_remove


class ShadowGitMaintenance:
    """Mixin providing first-use setup and maintenance operations for ShadowGitSnapshotStore.

    The host class provides the paths, the project registry accessors and the git runner declared below.
    """

    _git_dir: Path
    _store_path: Path
    _refs_prefix: str
    _projects_dir: str
    _indexes_dir: str
    _initialized: bool
    _init_lock: asyncio.Lock

    if TYPE_CHECKING:

        def _project_ref(self, proj_hash: str) -> str: ...

        def _project_index(self, proj_hash: str) -> Path: ...

        def _project_meta_path(self, proj_hash: str) -> Path: ...

        async def _run_cmd(
            self, *args: str, env: dict[str, str] | None = None, stdin_data: bytes | None = None
        ) -> str: ...

        async def _git_in_store(self, *args: str) -> str: ...

    def _bare_env(self) -> dict[str, str]:
        """Build a clean env for store-level git commands."""
        env = os.environ.copy()
        env["GIT_DIR"] = str(self._git_dir)
        env["GIT_CONFIG_GLOBAL"] = os.devnull
        env["GIT_CONFIG_SYSTEM"] = os.devnull
        for k in ("GIT_WORK_TREE", "GIT_INDEX_FILE"):
            env.pop(k, None)
        return env

    async def _ensure_initialized(self) -> None:
        """Create the shared bare repo on first use.

        The API, a chat turn and the airbag all reach the store on first use, often together. Two
        ``git init --bare`` runs into one directory fail copying the templates, and a caller that sees
        ``HEAD`` while the first one is still configuring the repo would run git against a half-built
        store, so one initializer runs and the rest wait for it.
        """
        if self._initialized:
            return
        async with self._init_lock:
            if self._initialized:
                return
            self._git_dir.mkdir(parents=True, exist_ok=True)
            head_file = self._git_dir / "HEAD"
            if not head_file.exists() or head_file.stat().st_size == 0:
                await self._init_bare_repo()
            self._initialized = True

    async def _init_bare_repo(self) -> None:
        """Initialize the shared bare repo with proper excludes."""
        init_env = os.environ.copy()
        for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
            init_env.pop(k, None)
        init_env["GIT_CONFIG_GLOBAL"] = os.devnull
        init_env["GIT_CONFIG_SYSTEM"] = os.devnull
        await self._run_cmd("git", "init", "--bare", str(self._git_dir), env=init_env)

        await self._git_in_store("config", "gc.auto", "0")
        await self._git_in_store("config", "user.name", "Myrm Snapshot")
        await self._git_in_store("config", "user.email", "snapshot@myrm.local")

        exclude_dir = self._git_dir / "info"
        exclude_dir.mkdir(parents=True, exist_ok=True)
        (exclude_dir / "exclude").write_text(DEFAULT_EXCLUDES)

        (self._git_dir / self._indexes_dir).mkdir(exist_ok=True)
        (self._git_dir / self._projects_dir).mkdir(exist_ok=True)

    async def drop_unstorable_from_index(self, env: dict[str, str], wp: Path) -> None:
        """Remove oversized and credential files from the git index.

        ``git add --all`` stages the whole worktree, so a credential present on
        disk would be committed into the shadow repository and kept there across
        every snapshot. Credentials are dropped by the same rule list the shell
        pre-flight, the file tools and the local snapshot store use. The check
        stats every tracked file, so it runs in a worker thread.
        """
        try:
            ls_output = await self._run_cmd("git", "ls-files", "--cached", env=env)
        except RuntimeError:
            return

        for f in await asyncio.to_thread(_unstorable_paths, ls_output, wp):
            with contextlib.suppress(RuntimeError):
                await self._run_cmd("git", "rm", "--cached", "--quiet", f, env=env)

    async def find_project_for_commit(self, commit_hash: str) -> tuple[str | None, str | None]:
        """Find which project a commit belongs to by checking all refs."""
        projects_dir = self._git_dir / self._projects_dir
        if not projects_dir.exists():
            return None, None

        for meta_file in projects_dir.iterdir():
            if meta_file.suffix != ".json":
                continue
            proj_hash = meta_file.stem
            ref = self._project_ref(proj_hash)

            try:
                env = self._bare_env()
                await self._run_cmd("git", "merge-base", "--is-ancestor", commit_hash, ref, env=env)
            except RuntimeError:
                try:
                    tip = await self._run_cmd("git", "rev-parse", ref, env=env)
                    if tip.strip() != commit_hash:
                        continue
                except RuntimeError:
                    continue

            try:
                meta = json.loads(meta_file.read_text())
                return proj_hash, meta.get("workdir")
            except (json.JSONDecodeError, KeyError):
                continue

        return None, None

    async def maybe_prune(self) -> None:
        """Auto-prune orphan projects and run gc if needed (idempotent, once per interval)."""
        marker = self._store_path / _PRUNE_MARKER
        now = time.time()

        if marker.exists():
            try:
                last_prune = float(marker.read_text().strip())
                if now - last_prune < _PRUNE_INTERVAL_S:
                    return
            except (ValueError, OSError):
                pass

        await self._prune_orphan_projects()
        await self._enforce_global_size_cap()
        marker.write_text(str(now))

    async def _prune_orphan_projects(self) -> None:
        """Remove refs, indexes, and metadata for projects whose workdir no longer exists."""
        projects_dir = self._git_dir / self._projects_dir
        if not projects_dir.exists():
            return

        for meta_file in projects_dir.iterdir():
            if meta_file.suffix != ".json":
                continue
            try:
                meta = json.loads(meta_file.read_text())
                workdir = meta.get("workdir", "")
                if workdir and not Path(workdir).exists():
                    proj_hash = meta_file.stem
                    ref = self._project_ref(proj_hash)
                    try:
                        env = self._bare_env()
                        await self._run_cmd("git", "update-ref", "-d", ref, env=env)
                    except RuntimeError:
                        pass

                    index_file = self._project_index(proj_hash)
                    if index_file.exists():
                        index_file.unlink(missing_ok=True)
                    meta_file.unlink(missing_ok=True)
                    logger.info("Pruned orphan project %s (workdir: %s)", proj_hash, workdir)
            except (json.JSONDecodeError, OSError):
                continue

    async def _enforce_global_size_cap(self) -> None:
        """Run git gc when store exceeds the global size cap."""
        try:
            store_size_mb = sum(f.stat().st_size for f in self._git_dir.rglob("*") if f.is_file()) / (1024 * 1024)
            if store_size_mb > _MAX_TOTAL_SIZE_MB:
                await self._git_in_store("gc", "--prune=now")
                logger.info("Ran git gc (store was %.1f MB)", store_size_mb)
        except (OSError, RuntimeError) as e:
            logger.debug("Size check/gc failed: %s", e)
