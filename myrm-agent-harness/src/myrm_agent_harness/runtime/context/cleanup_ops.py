"""Context cleanup entrypoints.

[INPUT]
- runtime.context.cleanup::CONTEXT_RETENTION_DAYS, cleanup_context_files_async, cleanup_context_files_local (POS: Context file cleanup with a single retention window.)
- runtime.context.instance_metrics::record_cleanup (POS: Context operation metrics for monitoring and observability.)

[OUTPUT]
- cleanup_orphan_context_files_async: async orphan cleanup that honours recorded reads.
- cleanup_orphan_context_files: local synchronous orphan cleanup by modification time.

[POS]
Runtime context cleanup operations. Owns the orphan cleanup entrypoints: the retention window is the only
lifecycle of a context file, so a session's files are never removed because an agent or a turn ended.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from myrm_agent_harness.runtime.context.cleanup import (
    CONTEXT_RETENTION_DAYS,
    cleanup_context_files_async,
    cleanup_context_files_local,
)
from myrm_agent_harness.runtime.context.instance_metrics import record_cleanup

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
