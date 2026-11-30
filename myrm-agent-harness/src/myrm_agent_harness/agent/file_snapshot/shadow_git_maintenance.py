"""Shadow Git maintenance utilities — first-use setup, pruning, repair, and workspace validation.

[INPUT]
shadow_git_store::_REFS_PREFIX, _PROJECTS_DIR (POS: Shadow Git constants.)
core.security.path::is_sensitive_file (POS: path security domain)

[OUTPUT]
DEFAULT_EXCLUDES: Ignore rules written into the shared bare repo when it is created.
ShadowGitMaintenance: Mixin providing first-use creation of the shared bare repo
    (one initializer at a time), auto-prune, orphan detection, repair,
    oversized workspace detection, and project-commit lookup. Its index cleanup
    drops credential paths alongside oversized files, so a staged worktree
    cannot commit a secret into the shadow repository. The workspace walk and
    the per-file index check run in worker threads: both touch every file of
    the workspace, so on the event loop they would stall it for as long as a
    large workspace takes to read.

[POS]
Maintenance mixin for shadow Git snapshot stores. Handles first-use creation of
    the shared bare repo, auto-pruning of orphan projects, global size cap
    enforcement, corruption repair, and workspace size validation.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import time
from pathlib import Path

from myrm_agent_harness.core.security.path import is_sensitive_file
from myrm_agent_harness.utils.logger_utils import get_agent_logger

logger = get_agent_logger(__name__)

_PRUNE_MARKER = ".last_prune"
_PRUNE_INTERVAL_S = 86400  # 24 hours
_MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB
_MAX_FILE_COUNT = 50_000
_MAX_TOTAL_SIZE_MB = 2048  # 2 GB global cap

_SKIP_DIRS = {"node_modules", ".venv", "venv", "__pycache__"}

DEFAULT_EXCLUDES = (
    "node_modules/\n.venv/\nvenv/\nenv/\n__pycache__/\n.cache/\n.pytest_cache/\n"
    ".mypy_cache/\n.ruff_cache/\ndist/\nbuild/\ntarget/\nout/\n.next/\n.nuxt/\n"
    ".git/\n.hg/\n.svn/\n.DS_Store\nThumbs.db\n.myrm/\n.agent/\n"
    "*.sqlite\n*.sqlite3\n*.db\n*.mp4\n*.mov\n*.avi\n*.zip\n*.tar.gz\n*.tar.bz2\n"
    "*.7z\n*.rar\n*.jar\n*.war\n*.pyc\n*.pyo\n.idea/\n.vscode/\n*.log\n"
)


def _exceeds_file_limit(workspace: Path) -> bool:
    """Whether ``workspace`` holds more than ``_MAX_FILE_COUNT`` files outside the directories a snapshot skips."""
    count = 0
    try:
        for _root, dirs, files in os.walk(workspace):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in _SKIP_DIRS]
            count += len(files)
            if count > _MAX_FILE_COUNT:
                return True
    except OSError:
        return True
    return False


def _unstorable_paths(tracked: str, wp: Path) -> list[str]:
    """The staged paths a snapshot must not keep: credentials and files above ``_MAX_FILE_SIZE_BYTES``."""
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
            if file_path.exists() and file_path.stat().st_size > _MAX_FILE_SIZE_BYTES:
                to_remove.append(stripped)
        except OSError:
            continue
    return to_remove


class ShadowGitMaintenance:
    """Mixin providing first-use setup and maintenance operations for ShadowGitSnapshotStore.

    Expects the host class to provide:
      - _git_dir: Path
      - _store_path: Path
      - _refs_prefix: str
      - _projects_dir: str
      - _indexes_dir: str
      - _initialized: bool
      - _init_lock: asyncio.Lock
      - _project_ref(hash) -> str
      - _project_index(hash) -> Path
      - _project_meta_path(hash) -> Path
      - _run_cmd(*args, env, stdin_data) -> str
      - _git_in_store(*args) -> str
    """

    _git_dir: Path
    _store_path: Path
    _refs_prefix: str
    _projects_dir: str
    _indexes_dir: str
    _initialized: bool
    _init_lock: asyncio.Lock

    def _project_ref(self, proj_hash: str) -> str:
        raise NotImplementedError

    def _project_index(self, proj_hash: str) -> Path:
        raise NotImplementedError

    def _project_meta_path(self, proj_hash: str) -> Path:
        raise NotImplementedError

    async def _run_cmd(self, *args: str, env: dict[str, str] | None = None, stdin_data: bytes | None = None) -> str:
        raise NotImplementedError

    async def _git_in_store(self, *args: str) -> str:
        raise NotImplementedError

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

    async def is_oversized_workspace(self, working_dir: str) -> bool:
        """Check if workspace has too many files to snapshot safely.

        The walk covers up to ``_MAX_FILE_COUNT`` files; it runs in a worker thread so a large workspace never holds
        the event loop.
        """
        return await asyncio.to_thread(_exceeds_file_limit, Path(working_dir))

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

    async def repair_if_corrupted(self) -> bool:
        """Check for corruption and re-init if needed."""
        head_file = self._git_dir / "HEAD"
        if not head_file.exists() or head_file.stat().st_size == 0:
            logger.warning("Shadow store HEAD missing/empty, re-initializing")
            shutil.rmtree(self._git_dir, ignore_errors=True)
            # _initialized will be set to False by the caller
            return True
        return False
