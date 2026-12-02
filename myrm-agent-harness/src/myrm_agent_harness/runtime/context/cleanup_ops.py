"""Context cleanup entrypoints.

[INPUT]
- runtime.context.cleanup::CONTEXT_RETENTION_DAYS, cleanup_context_files_async, cleanup_context_files_local (POS: Context file cleanup with a single retention window.)
- runtime.context.file_access_tracker::get_file_access_tracker (POS: File access tracking system for context files. Unless configured, the database lives in the context root in effect when the tracker is created, so it follows a root rebound at startup.)
- runtime.context.instance_metrics::record_cleanup (POS: Context operation metrics for monitoring and observability.)
- runtime.paths.execution_paths::DEFAULT_SESSION_KEY, SYSTEM_CONTEXT_DIR, get_context_root, get_context_session_dir, sanitize_path_segment (POS: Unified execution path constants and utilities.)

[OUTPUT]
- cleanup_orphan_context_files_async: async orphan cleanup that honours recorded reads.
- cleanup_orphan_context_files: local synchronous orphan cleanup by modification time.
- remove_session_context: remove a deleted session's access records and, when its id is its own directory key, the whole directory with the files of any other id that shares the key; the shared names system and default lose nothing.

[POS]
Runtime context cleanup operations: the orphan cleanup entrypoints and the removal of a deleted session's content in
the context root. The context root keeps a session's files until they age out or, for an id that is its own directory
key and not a shared name, the session is deleted; an agent or a turn ending never removes them.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from myrm_agent_harness.runtime.context.cleanup import (
    CONTEXT_RETENTION_DAYS,
    cleanup_context_files_async,
    cleanup_context_files_local,
)
from myrm_agent_harness.runtime.context.file_access_tracker import get_file_access_tracker
from myrm_agent_harness.runtime.context.instance_metrics import record_cleanup
from myrm_agent_harness.runtime.paths.execution_paths import (
    DEFAULT_SESSION_KEY,
    SYSTEM_CONTEXT_DIR,
    get_context_root,
    get_context_session_dir,
    sanitize_path_segment,
)

if TYPE_CHECKING:
    from myrm_agent_harness.runtime.context.file_access_tracker import FileAccessTracker

logger = logging.getLogger(__name__)

# Names no single session owns: the host keeps its state in one, and every id without a key of its own falls back to
# the other.
_SHARED_NAMES = frozenset({SYSTEM_CONTEXT_DIR, DEFAULT_SESSION_KEY})


async def cleanup_orphan_context_files_async(
    retention_days: int = CONTEXT_RETENTION_DAYS,
    access_tracker: FileAccessTracker | None = None,
) -> int:
    """Clean up context files nothing has read or written for ``retention_days``."""
    try:
        cleaned_count = await cleanup_context_files_async(retention_days=retention_days, access_tracker=access_tracker)
        if cleaned_count > 0:
            logger.info("Orphan cleanup completed: cleaned %d files (retention=%dd)", cleaned_count, retention_days)
            record_cleanup("orphan", cleaned_count)
        return cleaned_count
    except Exception as exc:
        logger.warning("Orphan cleanup failed: %s", exc)
        return 0


def cleanup_orphan_context_files(retention_days: int = CONTEXT_RETENTION_DAYS) -> int:
    """Clean up context files not modified for ``retention_days``, using the local filesystem only."""
    try:
        cleaned_count = cleanup_context_files_local(retention_days)
        if cleaned_count > 0:
            logger.info("Orphan cleanup completed: cleaned %d files older than %d days", cleaned_count, retention_days)
            record_cleanup("orphan", cleaned_count)
        return cleaned_count
    except Exception as exc:
        logger.warning("Orphan cleanup failed: %s", exc)
        return 0


async def remove_session_context(session_id: str) -> None:
    """Remove a deleted session's access records and, when its id is its own directory key, its directory.

    The directory is named by a lossy key of the id (``sanitize_path_segment``): the offload writers put their files
    there, while the manifest helpers address the raw id, so the branch and pin manifests share it only when the id is
    its own key. Only then is it removed, with everything in it: deleting ``a_b`` takes along what ``a:b`` offloaded
    into the same directory, while deleting ``a:b`` leaves the directory of ``a_b``, which another chat may own, alone,
    and its own manifests stay in the directory named after its raw id. An id that names a shared directory loses
    nothing at all, neither the directory nor the records: ``system`` holds host state, and ``default`` serves every id
    without a key, records included. Case is folded because common filesystems do not tell ``System`` from ``system``. A
    symlinked session directory is refused instead of followed. A host without a context root is left alone, because
    opening the access tracker would create one.

    Raises:
        OSError: The session directory could not be removed.
    """
    if not session_id or session_id.casefold() in _SHARED_NAMES or not Path(get_context_root()).is_dir():
        return

    if sanitize_path_segment(session_id) == session_id:
        session_dir = Path(get_context_session_dir(session_id))
        if session_dir.is_dir():
            await asyncio.to_thread(shutil.rmtree, session_dir)

    tracker = await get_file_access_tracker()
    await tracker.delete_session_records(session_id)
