"""What an external agent is told about finishing a task.

[OUTPUT]
- with_completion_note: the task context followed by how to close the work

[POS]
The task context is neutral: it says what to do, not how a task ends. An external agent has no ``kanban_complete`` to
call; it ends by answering, and that answer is what the task keeps as its result, so it is asked for one.
"""

from __future__ import annotations

_COMPLETION_NOTE = (
    "## When you finish\n"
    "Work in the current directory. End with a short summary of what you did and anything left open: it is saved as "
    "the task's result."
)


def with_completion_note(context: str) -> str:
    return f"{context}\n\n{_COMPLETION_NOTE}"
