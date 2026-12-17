"""Unit tests for FileActivityObserver — records file writes to FileActivityTracker."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import patch

import pytest

from myrm_agent_harness.agent.meta_tools.file_ops.core.file_activity_tracker import (
    ConflictLevel,
    get_file_activity_tracker,
)
from myrm_agent_harness.agent.meta_tools.file_ops.observers.activity_observer import (
    FileActivityObserver,
)

_OBSERVER = "myrm_agent_harness.agent.meta_tools.file_ops.observers.activity_observer"
_TEN_LINES = "\n".join(f"line {n}" for n in range(1, 11))


@contextmanager
def _acting_as(task_id: str | None) -> Iterator[None]:
    """Run as the subagent ``task_id``, or as the main agent when it is None."""
    with (
        patch(f"{_OBSERVER}.get_is_subagent", return_value=task_id is not None),
        patch(f"{_OBSERVER}.get_subagent_task_id", return_value=task_id),
    ):
        yield


class TestFileActivityObserver:
    """Tests for FileActivityObserver event handling."""

    def setup_method(self) -> None:
        self.observer = FileActivityObserver()
        get_file_activity_tracker().clear()

    @pytest.mark.asyncio
    async def test_on_file_created_records_write_in_subagent(self) -> None:
        with (
            patch(
                "myrm_agent_harness.agent.meta_tools.file_ops.observers.activity_observer.get_is_subagent",
                return_value=True,
            ),
            patch(
                "myrm_agent_harness.agent.meta_tools.file_ops.observers.activity_observer.get_subagent_task_id",
                return_value="task-1",
            ),
        ):
            await self.observer.on_file_created("/f.py", "line1\nline2\nline3")

        tracker = get_file_activity_tracker()
        result = tracker.check_conflict("other-agent", "/f.py", 1, 3)
        assert result is not None
        assert result.conflicting_agent_id == "task-1"

    @pytest.mark.asyncio
    async def test_on_file_created_noop_when_not_subagent(self) -> None:
        with patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.observers.activity_observer.get_is_subagent",
            return_value=False,
        ):
            await self.observer.on_file_created("/f.py", "content")

        tracker = get_file_activity_tracker()
        assert tracker.check_conflict("any", "/f.py", 1, 1) is None

    @pytest.mark.asyncio
    async def test_on_file_modified_records_changed_range(self) -> None:
        old = "a\nb\nc\nd\ne"
        new = "a\nX\nY\nd\ne"

        with (
            patch(
                "myrm_agent_harness.agent.meta_tools.file_ops.observers.activity_observer.get_is_subagent",
                return_value=True,
            ),
            patch(
                "myrm_agent_harness.agent.meta_tools.file_ops.observers.activity_observer.get_subagent_task_id",
                return_value="task-2",
            ),
        ):
            await self.observer.on_file_modified("/f.py", old, new)

        tracker = get_file_activity_tracker()
        # Lines 2-3 changed
        result = tracker.check_conflict("other-agent", "/f.py", 2, 3)
        assert result is not None
        assert result.conflicting_agent_id == "task-2"
        assert result.level.value == "overlapping"

    @pytest.mark.asyncio
    async def test_on_file_modified_noop_when_not_subagent(self) -> None:
        with patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.observers.activity_observer.get_is_subagent",
            return_value=False,
        ):
            await self.observer.on_file_modified("/f.py", "old", "new")

        tracker = get_file_activity_tracker()
        assert tracker.check_conflict("any", "/f.py", 1, 1) is None

    @pytest.mark.asyncio
    async def test_on_file_created_empty_content(self) -> None:
        with (
            patch(
                "myrm_agent_harness.agent.meta_tools.file_ops.observers.activity_observer.get_is_subagent",
                return_value=True,
            ),
            patch(
                "myrm_agent_harness.agent.meta_tools.file_ops.observers.activity_observer.get_subagent_task_id",
                return_value="task-empty",
            ),
        ):
            await self.observer.on_file_created("/empty.py", "")

        tracker = get_file_activity_tracker()
        result = tracker.check_conflict("other", "/empty.py", 1, 1)
        assert result is not None
        assert result.conflicting_agent_id == "task-empty"

    @pytest.mark.asyncio
    async def test_on_file_viewed_is_noop(self) -> None:
        await self.observer.on_file_viewed("/f.py")

    @pytest.mark.asyncio
    async def test_a_write_of_another_subagent_moves_the_records_along_with_the_file(self) -> None:
        edited = _TEN_LINES.replace("line 8", "line 8 by one")
        with _acting_as("task-1"):
            await self.observer.on_file_modified("/f.py", _TEN_LINES, edited)
        with _acting_as("task-2"):
            await self.observer.on_file_modified("/f.py", edited, "new a\nnew b\nnew c\n" + edited)

        tracker = get_file_activity_tracker()
        moved = tracker.check_conflict("task-3", "/f.py", 11, 11)
        assert moved is not None
        assert (moved.level, moved.conflicting_agent_id, moved.conflicting_lines) == (
            ConflictLevel.OVERLAPPING,
            "task-1",
            (11, 11),
        )
        # Line 8 of the file as it is now is text nobody wrote.
        left_behind = tracker.check_conflict("task-3", "/f.py", 8, 8)
        assert left_behind is not None
        assert left_behind.level == ConflictLevel.SAME_FILE_NON_OVERLAPPING

    @pytest.mark.asyncio
    async def test_a_write_of_the_main_agent_moves_the_records_without_recording_itself(self) -> None:
        edited = _TEN_LINES.replace("line 8", "line 8 by one")
        with _acting_as("task-1"):
            await self.observer.on_file_modified("/f.py", _TEN_LINES, edited)
        with _acting_as(None):
            await self.observer.on_file_modified("/f.py", edited, "top\n" + edited)

        tracker = get_file_activity_tracker()
        moved = tracker.check_conflict("task-2", "/f.py", 9, 9)
        assert moved is not None
        assert (moved.conflicting_agent_id, moved.conflicting_lines) == ("task-1", (9, 9))
        assert tracker.check_conflict("task-1", "/f.py", 1, 1) is None

    @pytest.mark.asyncio
    async def test_a_change_made_outside_the_file_tools_is_followed_at_the_next_write(self) -> None:
        edited = _TEN_LINES.replace("line 8", "line 8 by one")
        with _acting_as("task-1"):
            await self.observer.on_file_modified("/f.py", _TEN_LINES, edited)
        # A shell command put two lines at the top; the next write finds the file that way.
        found = "shell a\nshell b\n" + edited
        with _acting_as("task-2"):
            await self.observer.on_file_modified("/f.py", found, found.replace("line 2", "line 2 by two"))

        moved = get_file_activity_tracker().check_conflict("task-3", "/f.py", 10, 10)
        assert moved is not None
        assert (moved.conflicting_agent_id, moved.conflicting_lines) == ("task-1", (10, 10))

    @pytest.mark.asyncio
    async def test_a_create_of_the_main_agent_records_nothing(self) -> None:
        with _acting_as(None):
            await self.observer.on_file_created("/f.py", _TEN_LINES)

        assert get_file_activity_tracker().check_conflict("any", "/f.py", 1, 10) is None

    def teardown_method(self) -> None:
        get_file_activity_tracker().clear()
