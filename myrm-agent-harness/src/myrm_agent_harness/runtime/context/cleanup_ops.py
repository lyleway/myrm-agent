"""Context cleanup entrypoints.

[INPUT]
- runtime.context.cleanup::CONTEXT_RETENTION_DAYS, cleanup_context_files_async, cleanup_context_files_local (POS: Context file cleanup with a single retention window.)
- runtime.context.file_access_tracker::get_file_access_tracker (POS: File access tracking system for context files. Unless configured, the database lives in the context root in effect when the tracker is created, so it follows a root rebound at startup.)
- runtime.context.instance_metrics::record_cleanup (POS: Context operation metrics for monitoring and observability.)
- runtime.paths.execution_paths::get_context_root, get_context_session_dir (POS: Unified execution path constants and utilities.)

[OUTPUT]
- cleanup_orphan_context_files_async: async orphan cleanup that honours recorded reads.
- cleanup_orphan_context_files: local synchronous orphan cleanup by modification time.
- remove_session_context: remove the directory and the access records a deleted session left in the context root.

[POS]
Runtime context cleanup operations. Owns the orphan cleanup entrypoints and the removal of a deleted session's content
in the context root. The context root keeps a session's files until they age out or the session is deleted; an agent
or a turn ending never removes them.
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
from myrm_agent_harness.runtime.paths.execution_paths import get_context_root, get_context_session_dir

if TYPE_CHECKING:
    from myrm_agent_harness.runtime.context.file_access_tracker import FileAccessTracker

logger = logging.getLogger(__name__)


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
    """Remove what a deleted session left in the context root: its directory and its access records.

    The directory holds the offload files and the branch and pin manifests of the session. It is addressed the way
    every writer addresses it, through the sanitised session id, so an id never reaches another directory; a symlinked
    session directory is refused instead of followed. A host without a context root is left alone, because opening the
    access tracker would create one.

    Raises:
        OSError: The session directory could not be removed.
    """
    if not session_id or not Path(get_context_root()).is_dir():
        return

    session_dir = Path(get_context_session_dir(session_id))
    if session_dir.is_dir():
        await asyncio.to_thread(shutil.rmtree, session_dir)

    tracker = await get_file_access_tracker()
    await tracker.delete_session_records(session_id)
