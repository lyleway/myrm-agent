"""File edit conflict guard helpers.

[INPUT]
- agent.middlewares._session_context::get_is_subagent, get_subagent_task_id (POS: ContextVar for subagent identity)
- core.file_activity_tracker::get_file_activity_tracker, changed_line_range (POS: 文件活动跟踪器,行级冲突检测)

[OUTPUT]
- check_edit_conflict_pre_write: pre-write conflict guard for an edit, on the lines the edit changes, against records that follow the file.
- check_conflict_pre_write: pre-write conflict guard for an explicit line range.

[POS]
File edit conflict guard. Blocks overlapping concurrent subagent edits.
"""

import logging

from myrm_agent_harness.agent.middlewares._session_context import (
    get_is_subagent,
    get_subagent_task_id,
)

from .file_activity_tracker import changed_line_range, get_file_activity_tracker

logger = logging.getLogger(__name__)


def check_edit_conflict_pre_write(path: str, old_content: str, new_content: str) -> str | None:
    """Check an edit of ``path`` for concurrent subagent conflicts on the lines the edit changes.

    The lines come from the same pair of contents the activity observer records the write under, so the edit is
    judged on the lines it changes and on no more. The records are first carried to ``old_content``, the file as the
    edit finds it, so they name the lines the other agents' text sits on now. Only a subagent is checked, and only
    then are the lines worked out.
    """
    if not get_is_subagent():
        return None
    get_file_activity_tracker().follow(path, old_content)
    return check_conflict_pre_write(path, *changed_line_range(old_content, new_content))


def check_conflict_pre_write(path: str, line_start: int, line_end: int) -> str | None:
    """Check for concurrent subagent file conflicts before writing."""
    if not get_is_subagent():
        return None

    agent_id = get_subagent_task_id() or "__main__"
    tracker = get_file_activity_tracker()
    conflict = tracker.check_conflict(agent_id, path, line_start, line_end)

    if conflict is None:
        return None

    message = conflict.to_message(path)

    if conflict.is_blocking:
        logger.warning("[subagent:%s] Blocking file conflict: %s", agent_id, message)
        raise ValueError(message)

    logger.info("[subagent:%s] Non-blocking file conflict: %s", agent_id, message)
    return message


__all__ = ["check_conflict_pre_write", "check_edit_conflict_pre_write"]
