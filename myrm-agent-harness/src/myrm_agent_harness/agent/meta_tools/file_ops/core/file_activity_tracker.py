"""File activity tracker for concurrent subagent conflict detection.

Maintains a per-file activity log recording which agent modified which lines.
Provides line-level overlap detection so the conflict validator can distinguish
between dangerous overlapping edits and safe non-overlapping parallel edits.
The lines of a record follow the file: whoever changes it afterwards, the record keeps naming the lines the agent wrote.

[INPUT]
- core.line_remap::common_affixes, remap_line_ranges (POS: Where the lines of one file content sit in another content)

[OUTPUT]
- FileActivityTracker: Singleton tracker for file write activities; its records follow the file as it changes
- changed_line_range: The lines that differ between two contents; the one definition of the range a write covers
- FileAccess: Dataclass recording a single file write access
- ConflictResult: Dataclass describing a detected conflict
- ConflictLevel: Enum for conflict severity
- get_file_activity_tracker: Module-level singleton accessor

[POS]
File activity tracker. Tracks which agent modified which files and line ranges,
enabling line-level conflict detection for concurrent subagent operations.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field, replace
from enum import StrEnum

from .line_remap import LineRange, common_affixes, remap_line_ranges


class ConflictLevel(StrEnum):
    """Severity of a file conflict between concurrent agents."""

    OVERLAPPING = "overlapping"
    SAME_FILE_NON_OVERLAPPING = "same_file_non_overlapping"


@dataclass(frozen=True, slots=True)
class FileAccess:
    """Records a single file write access by an agent."""

    agent_id: str
    line_start: int
    line_end: int
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class ConflictResult:
    """Describes a detected conflict between two agents editing the same file."""

    level: ConflictLevel
    conflicting_agent_id: str
    conflicting_lines: tuple[int, int]
    your_lines: tuple[int, int]
    seconds_ago: float

    @property
    def is_blocking(self) -> bool:
        return self.level == ConflictLevel.OVERLAPPING

    def to_message(self, path: str) -> str:
        ago = int(self.seconds_ago)
        if self.level == ConflictLevel.OVERLAPPING:
            return (
                f"File conflict: {path} lines {self.your_lines[0]}-{self.your_lines[1]} "
                f"overlap with lines {self.conflicting_lines[0]}-{self.conflicting_lines[1]} "
                f"modified by {self.conflicting_agent_id} {ago}s ago. "
                f"Read the latest version with file_read before editing."
            )
        return (
            f"File notice: {path} was also modified by {self.conflicting_agent_id} {ago}s ago "
            f"(lines {self.conflicting_lines[0]}-{self.conflicting_lines[1]}, non-overlapping with your "
            f"lines {self.your_lines[0]}-{self.your_lines[1]}). Proceeding safely."
        )


def _moved(access: FileAccess, lines: LineRange) -> FileAccess:
    """``access`` on ``lines``; the record itself when it did not move, which is most of them."""
    if lines == (access.line_start, access.line_end):
        return access
    return replace(access, line_start=lines[0], line_end=lines[1])


def changed_line_range(old: str, new: str) -> tuple[int, int]:
    """The 1-indexed lines that differ between ``old`` and ``new``, as one range.

    The range a write is recorded under and the range an edit is checked against both come from here, so one change
    reads as the same lines on both sides. The range covers the changed lines of ``old`` and of ``new``.
    """
    old_lines = old.split("\n")
    new_lines = new.split("\n")
    prefix, suffix = common_affixes(old_lines, new_lines)
    start = prefix + 1  # 1-indexed
    return start, max(len(old_lines) - suffix, len(new_lines) - suffix, start)


class FileActivityTracker:
    """Tracks file write activities across concurrent agents.

    Process-internal singleton. All subagents sharing the same Python process
    register their writes here, enabling pre-write conflict checks.

    The lines of a record are numbers into one version of the file, and any later change that adds or removes lines
    above them (another agent's edit, a formatter, a shell command) would leave them naming the wrong text. So each
    path remembers the content its records are numbered in, and ``follow`` carries them to the content the file has
    now before they are used.
    """

    __slots__ = ("_activities", "_contents")

    def __init__(self) -> None:
        # {normalized_path: [FileAccess, ...]}
        self._activities: dict[str, list[FileAccess]] = {}
        # {normalized_path: the file content its records are numbered in}; the keys are those of _activities
        self._contents: dict[str, str] = {}

    def record_write(self, agent_id: str, path: str, line_start: int, line_end: int, content: str) -> None:
        """Record a completed write; its lines are numbered in ``content``, the file as the write left it."""
        self.follow(path, content)
        norm = os.path.normpath(path)
        access = FileAccess(agent_id=agent_id, line_start=line_start, line_end=line_end)
        self._activities.setdefault(norm, []).append(access)
        self._contents[norm] = content

    def follow(self, path: str, content: str) -> None:
        """Move the records of ``path`` to where their lines sit in ``content``, the file as it is now.

        A record whose lines were removed is dropped. A path nobody has recorded a write to is not followed.
        """
        norm = os.path.normpath(path)
        accesses = self._activities.get(norm)
        if accesses is None or self._contents[norm] == content:
            return
        moved = remap_line_ranges(self._contents[norm], content, [(a.line_start, a.line_end) for a in accesses])
        kept = [_moved(access, lines) for access, lines in zip(accesses, moved, strict=True) if lines is not None]
        if kept:
            self._activities[norm] = kept
            self._contents[norm] = content
        else:
            del self._activities[norm]
            del self._contents[norm]

    def check_conflict(self, agent_id: str, path: str, line_start: int, line_end: int) -> ConflictResult | None:
        """Check if the proposed write conflicts with recent activity by other agents.

        Returns the most severe conflict found, or None if safe.
        """
        norm = os.path.normpath(path)
        accesses = self._activities.get(norm)
        if not accesses:
            return None

        now = time.time()
        worst: ConflictResult | None = None

        for access in accesses:
            if access.agent_id == agent_id:
                continue

            seconds_ago = now - access.timestamp

            if access.line_start <= line_end and line_start <= access.line_end:
                conflict = ConflictResult(
                    level=ConflictLevel.OVERLAPPING,
                    conflicting_agent_id=access.agent_id,
                    conflicting_lines=(access.line_start, access.line_end),
                    your_lines=(line_start, line_end),
                    seconds_ago=seconds_ago,
                )
                return conflict

            if worst is None or worst.level != ConflictLevel.OVERLAPPING:
                worst = ConflictResult(
                    level=ConflictLevel.SAME_FILE_NON_OVERLAPPING,
                    conflicting_agent_id=access.agent_id,
                    conflicting_lines=(access.line_start, access.line_end),
                    your_lines=(line_start, line_end),
                    seconds_ago=seconds_ago,
                )

        return worst

    def clear_agent(self, agent_id: str) -> None:
        """Remove all activity records for a specific agent (cleanup on task completion)."""
        for path in list(self._activities):
            remaining = [a for a in self._activities[path] if a.agent_id != agent_id]
            if remaining:
                self._activities[path] = remaining
            else:
                del self._activities[path]
                del self._contents[path]

    def clear(self) -> None:
        """Clear all activity records."""
        self._activities.clear()
        self._contents.clear()


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------

_tracker: FileActivityTracker | None = None


def get_file_activity_tracker() -> FileActivityTracker:
    """Get the process-wide FileActivityTracker singleton."""
    global _tracker
    if _tracker is None:
        _tracker = FileActivityTracker()
    return _tracker
