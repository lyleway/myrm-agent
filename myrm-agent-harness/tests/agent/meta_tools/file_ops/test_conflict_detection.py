"""Unit tests for file conflict detection integration in FileOperationService.

Tests the check_conflict_pre_write and check_edit_conflict_pre_write functions
that integrate FileActivityTracker with file operations.
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import patch

import pytest

from myrm_agent_harness.agent.meta_tools.file_ops.core.file_activity_tracker import (
    get_file_activity_tracker,
)
from myrm_agent_harness.agent.meta_tools.file_ops.core.file_conflict_guard import (
    check_conflict_pre_write,
    check_edit_conflict_pre_write,
)

_GUARD = "myrm_agent_harness.agent.meta_tools.file_ops.core.file_conflict_guard"
_FIVE_LINES = "".join(f"line {n}\n" for n in range(1, 6))
_HUNDRED_LINES = "".join(f"line {n}\n" for n in range(1, 101))


class TestCheckConflictPreWrite:
    """Tests for check_conflict_pre_write — integration with FileActivityTracker."""

    def setup_method(self) -> None:
        get_file_activity_tracker().clear()

    def test_no_check_when_not_subagent(self) -> None:
        """Should return None when not in a subagent context."""
        tracker = get_file_activity_tracker()
        tracker.record_write("other-agent", "/f.py", 1, 10, _HUNDRED_LINES)

        with patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.core.file_conflict_guard.get_is_subagent",
            return_value=False,
        ):
            result = check_conflict_pre_write("/f.py", 1, 10)
        assert result is None

    def test_blocking_conflict_raises(self) -> None:
        """Overlapping lines should raise ValueError."""
        tracker = get_file_activity_tracker()
        tracker.record_write("agent-a", "/f.py", 10, 20, _HUNDRED_LINES)

        with (
            patch(
                "myrm_agent_harness.agent.meta_tools.file_ops.core.file_conflict_guard.get_is_subagent",
                return_value=True,
            ),
            patch(
                "myrm_agent_harness.agent.meta_tools.file_ops.core.file_conflict_guard.get_subagent_task_id",
                return_value="agent-b",
            ),
            pytest.raises(ValueError, match="overlap"),
        ):
            check_conflict_pre_write("/f.py", 15, 25)

    def test_non_blocking_conflict_returns_warning(self) -> None:
        """Same file, non-overlapping lines should return a warning string."""
        tracker = get_file_activity_tracker()
        tracker.record_write("agent-a", "/f.py", 1, 10, _HUNDRED_LINES)

        with (
            patch(
                "myrm_agent_harness.agent.meta_tools.file_ops.core.file_conflict_guard.get_is_subagent",
                return_value=True,
            ),
            patch(
                "myrm_agent_harness.agent.meta_tools.file_ops.core.file_conflict_guard.get_subagent_task_id",
                return_value="agent-b",
            ),
        ):
            result = check_conflict_pre_write("/f.py", 20, 30)
        assert result is not None
        assert "non-overlapping" in result.lower()

    def test_no_conflict_returns_none(self) -> None:
        """Different file, should return None."""
        tracker = get_file_activity_tracker()
        tracker.record_write("agent-a", "/a.py", 1, 10, _HUNDRED_LINES)

        with (
            patch(
                "myrm_agent_harness.agent.meta_tools.file_ops.core.file_conflict_guard.get_is_subagent",
                return_value=True,
            ),
            patch(
                "myrm_agent_harness.agent.meta_tools.file_ops.core.file_conflict_guard.get_subagent_task_id",
                return_value="agent-b",
            ),
        ):
            result = check_conflict_pre_write("/b.py", 1, 10)
        assert result is None

    def test_subagent_task_id_none_uses_main(self) -> None:
        """When get_subagent_task_id returns None, falls back to '__main__'."""
        tracker = get_file_activity_tracker()
        tracker.record_write("other", "/f.py", 1, 10, _HUNDRED_LINES)

        with (
            patch(
                "myrm_agent_harness.agent.meta_tools.file_ops.core.file_conflict_guard.get_is_subagent",
                return_value=True,
            ),
            patch(
                "myrm_agent_harness.agent.meta_tools.file_ops.core.file_conflict_guard.get_subagent_task_id",
                return_value=None,
            ),
        ):
            result = check_conflict_pre_write("/f.py", 20, 30)
        assert result is not None
        assert "non-overlapping" in result.lower()

    def teardown_method(self) -> None:
        get_file_activity_tracker().clear()


class TestCheckEditConflictPreWrite:
    """check_edit_conflict_pre_write — an edit is judged on the lines it changes."""

    def setup_method(self) -> None:
        get_file_activity_tracker().clear()
        get_file_activity_tracker().record_write("agent-a", "/f.py", 4, 4, _FIVE_LINES)

    def teardown_method(self) -> None:
        get_file_activity_tracker().clear()

    @pytest.fixture
    def as_subagent(self) -> Iterator[None]:
        with patch.multiple(_GUARD, get_is_subagent=lambda: True, get_subagent_task_id=lambda: "agent-b"):
            yield

    def test_an_edit_of_the_main_agent_is_not_checked(self) -> None:
        new = _FIVE_LINES.replace("line 4", "line 4 by main")

        with patch(f"{_GUARD}.get_is_subagent", return_value=False):
            assert check_edit_conflict_pre_write("/f.py", _FIVE_LINES, new) is None

    def test_an_edit_of_a_line_another_agent_changed_is_blocked(self, as_subagent: None) -> None:
        new = _FIVE_LINES.replace("line 4", "line 4 by b")

        with pytest.raises(ValueError, match="overlap"):
            check_edit_conflict_pre_write("/f.py", _FIVE_LINES, new)

    def test_an_edit_of_the_line_above_gets_a_notice_not_a_block(self, as_subagent: None) -> None:
        new = _FIVE_LINES.replace("line 3\n", "line 3 by b\n")

        result = check_edit_conflict_pre_write("/f.py", _FIVE_LINES, new)

        assert result is not None
        assert "non-overlapping" in result.lower()

    def test_an_edit_of_a_file_nobody_else_wrote_gets_no_notice(self, as_subagent: None) -> None:
        new = _FIVE_LINES.replace("line 3", "line 3 by b")

        assert check_edit_conflict_pre_write("/other.py", _FIVE_LINES, new) is None

    def test_the_records_follow_the_file_the_edit_finds(self, as_subagent: None) -> None:
        # Two lines were added at the top since agent-a wrote: its line 4 is line 6 now.
        found = "line 0a\nline 0b\n" + _FIVE_LINES

        with pytest.raises(ValueError, match="overlap"):
            check_edit_conflict_pre_write("/f.py", found, found.replace("line 4\n", "line 4 by b\n"))

    def test_the_numbers_a_record_left_behind_block_nothing(self, as_subagent: None) -> None:
        found = "line 0a\nline 0b\n" + _FIVE_LINES
        # Line 4 of the file as found is text nobody but the editor touched.
        edit_of_line_4 = found.replace("line 2\n", "line 2 by b\n")

        result = check_edit_conflict_pre_write("/f.py", found, edit_of_line_4)

        assert result is not None
        assert "non-overlapping" in result.lower()

    def test_a_record_whose_lines_are_gone_gives_no_notice(self, as_subagent: None) -> None:
        found = _FIVE_LINES.replace("line 4\n", "")

        assert check_edit_conflict_pre_write("/f.py", found, found.replace("line 3", "line 3 by b")) is None
