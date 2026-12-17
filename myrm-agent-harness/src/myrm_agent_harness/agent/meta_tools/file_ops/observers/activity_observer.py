"""File activity observer — records write activities to the FileActivityTracker.

Runs after each successful file write/create, recording the agent ID and
affected line range so subsequent writes by other agents can detect conflicts,
and moving the tracker's records to where their lines sit in the file the write left.

[INPUT]
- .base::FileOperationObserver (POS: Observer base class)
- core.file_activity_tracker::get_file_activity_tracker, changed_line_range (POS: File activity tracker singleton and the range a write covers)
- agent.middlewares._session_context::get_subagent_task_id, get_is_subagent (POS: ContextVar for subagent identity)

[OUTPUT]
- FileActivityObserver: Observer that records file write activities and keeps the recorded lines on the text they name

[POS]
File activity observer. Records a subagent's file write activities (agent ID, path, line
range) to the FileActivityTracker after each successful write operation; a write by any
agent moves the records of its path along with the file.
"""

from __future__ import annotations

import logging

from myrm_agent_harness.agent.meta_tools.file_ops.core.file_activity_tracker import (
    changed_line_range,
    get_file_activity_tracker,
)
from myrm_agent_harness.agent.middlewares._session_context import get_is_subagent, get_subagent_task_id

from .base import FileOperationObserver

logger = logging.getLogger(__name__)

_DEFAULT_AGENT_ID = "__main__"


class FileActivityObserver(FileOperationObserver):
    """Records file write activities to the FileActivityTracker, and keeps its records on the lines they name.

    Only a subagent's write is recorded. Every write, the main agent's included, moves the records of its path to
    where their lines sit in the file the write left; a path nobody recorded costs one lookup.
    """

    async def on_file_created(self, path: str, content: str) -> None:
        tracker = get_file_activity_tracker()
        if not get_is_subagent():
            tracker.follow(path, content)
            return
        agent_id = get_subagent_task_id() or _DEFAULT_AGENT_ID
        tracker.record_write(agent_id, path, 1, content.count("\n") + 1, content)

    async def on_file_modified(self, path: str, old_content: str, new_content: str) -> None:
        tracker = get_file_activity_tracker()
        # The records first catch up with whatever changed the file outside the file tools, then with this write.
        tracker.follow(path, old_content)
        if not get_is_subagent():
            tracker.follow(path, new_content)
            return
        agent_id = get_subagent_task_id() or _DEFAULT_AGENT_ID
        line_start, line_end = changed_line_range(old_content, new_content)
        tracker.record_write(agent_id, path, line_start, line_end, new_content)

    async def on_file_viewed(self, path: str) -> None:
        pass
