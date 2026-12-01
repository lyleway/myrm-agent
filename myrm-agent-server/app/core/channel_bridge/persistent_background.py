"""Persistent background work metadata helpers (Kanban /btw + voice spawn SSOT).

[INPUT]
- (none — pure constants and predicates)

[OUTPUT]
- BACKGROUND_SOURCE_BTW, BACKGROUND_SOURCE_VOICE: metadata source literals
- INHERIT_APPROVAL_POLICY_KEY: metadata key of a task that asks to be judged under the saved approval policy
- is_persistent_background(): predicate for Kanban-backed background tasks
- inherits_approval_policy(): predicate for tasks that ask for the saved approval policy

[POS]
Server business layer. Shared by ChannelBackgroundTaskHandler, KanbanTaskRunner,
and event publishers.
"""

from __future__ import annotations

from typing import Final

BACKGROUND_SOURCE_BTW: Final = "btw"
BACKGROUND_SOURCE_VOICE: Final = "voice"

INHERIT_APPROVAL_POLICY_KEY: Final = "inherit_approval_policy"

_PERSISTENT_BACKGROUND_SOURCES: frozenset[str] = frozenset({BACKGROUND_SOURCE_BTW, BACKGROUND_SOURCE_VOICE})

__all__ = [
    "BACKGROUND_SOURCE_BTW",
    "BACKGROUND_SOURCE_VOICE",
    "INHERIT_APPROVAL_POLICY_KEY",
    "inherits_approval_policy",
    "is_persistent_background",
]


def is_persistent_background(metadata: dict[str, object] | None) -> bool:
    """Return True when task metadata marks a Kanban-backed background work item."""
    if not metadata:
        return False
    source = metadata.get("background_source")
    return isinstance(source, str) and source in _PERSISTENT_BACKGROUND_SOURCES


def inherits_approval_policy(metadata: dict[str, object] | None) -> bool:
    """Return True when the task asks to be judged under the user's saved approval policy.

    A task handed over from a live conversation continues a turn that policy governed, so the worker must not widen it
    by forcing approval-free mode on the task.
    """
    return metadata is not None and metadata.get(INHERIT_APPROVAL_POLICY_KEY) is True
