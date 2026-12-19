"""FileActivityTracker.follow: the records of a path move with the file's lines."""

from __future__ import annotations

import os

from myrm_agent_harness.agent.meta_tools.file_ops.core.file_activity_tracker import (
    ConflictLevel,
    FileActivityTracker,
)


def _numbered(count: int) -> str:
    return "\n".join(f"line {n}" for n in range(1, count + 1))


def _after_line(content: str, line: int, added: int) -> str:
    """``content`` with ``added`` new lines inserted after its line number ``line``."""
    lines = content.split("\n")
    return "\n".join(lines[:line] + [f"added {n}" for n in range(added)] + lines[line:])


def _without_lines(content: str, first: int, last: int) -> str:
    """``content`` without its lines ``first`` to ``last`` (1-indexed, inclusive)."""
    lines = content.split("\n")
    return "\n".join(lines[: first - 1] + lines[last:])


def _records(tracker: FileActivityTracker, path: str = "/f.py") -> list[tuple[str, int, int]]:
    return [(a.agent_id, a.line_start, a.line_end) for a in tracker._activities.get(os.path.normpath(path), [])]


class TestFollow:
    """The records follow the file: their lines keep naming the text the agent wrote."""

    def test_lines_added_above_move_a_record_down(self) -> None:
        tracker = FileActivityTracker()
        tracker.record_write("a", "/f.py", 20, 20, _numbered(30))

        tracker.follow("/f.py", _after_line(_numbered(30), 2, 10))

        assert _records(tracker) == [("a", 30, 30)]

    def test_the_lines_a_record_left_are_free_and_the_lines_it_moved_to_are_taken(self) -> None:
        tracker = FileActivityTracker()
        tracker.record_write("a", "/f.py", 20, 20, _numbered(30))
        tracker.follow("/f.py", _after_line(_numbered(30), 2, 10))

        left = tracker.check_conflict("b", "/f.py", 20, 20)
        moved = tracker.check_conflict("b", "/f.py", 30, 30)

        assert left is not None
        assert left.level == ConflictLevel.SAME_FILE_NON_OVERLAPPING
        assert moved is not None
        assert moved.level == ConflictLevel.OVERLAPPING
        assert moved.conflicting_lines == (30, 30)

    def test_lines_removed_above_move_a_record_up(self) -> None:
        tracker = FileActivityTracker()
        tracker.record_write("a", "/f.py", 20, 22, _numbered(30))

        tracker.follow("/f.py", _without_lines(_numbered(30), 3, 7))

        assert _records(tracker) == [("a", 15, 17)]

    def test_lines_added_below_leave_a_record_where_it_is(self) -> None:
        tracker = FileActivityTracker()
        tracker.record_write("a", "/f.py", 20, 22, _numbered(30))

        tracker.follow("/f.py", _after_line(_numbered(30), 25, 4))

        assert _records(tracker) == [("a", 20, 22)]

    def test_lines_added_inside_a_record_widen_it(self) -> None:
        tracker = FileActivityTracker()
        tracker.record_write("a", "/f.py", 10, 12, _numbered(30))

        tracker.follow("/f.py", _after_line(_numbered(30), 11, 3))

        assert _records(tracker) == [("a", 10, 15)]

    def test_every_record_moves_on_its_own(self) -> None:
        tracker = FileActivityTracker()
        for agent, line in (("a", 5), ("b", 15), ("c", 25)):
            tracker.record_write(agent, "/f.py", line, line, _numbered(30))

        tracker.follow("/f.py", _after_line(_numbered(30), 10, 4))

        assert _records(tracker) == [("a", 5, 5), ("b", 19, 19), ("c", 29, 29)]

    def test_a_record_whose_lines_were_removed_is_dropped_and_the_others_stay(self) -> None:
        tracker = FileActivityTracker()
        tracker.record_write("a", "/f.py", 20, 20, _numbered(30))
        tracker.record_write("b", "/f.py", 5, 5, _numbered(30))

        tracker.follow("/f.py", _without_lines(_numbered(30), 20, 20))

        assert _records(tracker) == [("b", 5, 5)]

    def test_a_path_whose_records_are_all_gone_is_forgotten(self) -> None:
        tracker = FileActivityTracker()
        tracker.record_write("a", "/f.py", 20, 20, _numbered(30))

        tracker.follow("/f.py", _without_lines(_numbered(30), 20, 20))

        assert tracker._activities == {}
        assert tracker._contents == {}
        assert tracker.check_conflict("b", "/f.py", 1, 30) is None

    def test_a_record_past_the_end_of_the_content_it_was_made_in_is_dropped(self) -> None:
        tracker = FileActivityTracker()
        tracker.record_write("a", "/f.py", 200, 210, _numbered(100))

        tracker.follow("/f.py", _numbered(101))

        assert _records(tracker) == []

    def test_following_the_content_a_record_is_numbered_in_changes_nothing(self) -> None:
        tracker = FileActivityTracker()
        tracker.record_write("a", "/f.py", 20, 22, _numbered(30))

        tracker.follow("/f.py", _numbered(30))

        assert _records(tracker) == [("a", 20, 22)]

    def test_a_path_nobody_wrote_to_is_not_followed(self) -> None:
        tracker = FileActivityTracker()

        tracker.follow("/never.py", _numbered(10))

        assert tracker._activities == {}
        assert tracker._contents == {}

    def test_the_path_is_normalized(self) -> None:
        tracker = FileActivityTracker()
        tracker.record_write("a", "./dir/../f.py", 20, 20, _numbered(30))

        tracker.follow("f.py", _after_line(_numbered(30), 2, 10))

        assert _records(tracker, "f.py") == [("a", 30, 30)]

    def test_a_write_carries_the_earlier_records_to_the_file_it_left(self) -> None:
        tracker = FileActivityTracker()
        tracker.record_write("a", "/f.py", 20, 20, _numbered(30))
        after_b = _after_line(_numbered(30), 2, 10)

        tracker.record_write("b", "/f.py", 3, 12, after_b)

        assert _records(tracker) == [("a", 30, 30), ("b", 3, 12)]

    def test_a_record_keeps_its_time_when_it_moves(self) -> None:
        tracker = FileActivityTracker()
        tracker.record_write("a", "/f.py", 20, 20, _numbered(30))
        written_at = tracker._activities[os.path.normpath("/f.py")][0].timestamp

        tracker.follow("/f.py", _after_line(_numbered(30), 2, 10))

        assert tracker._activities[os.path.normpath("/f.py")][0].timestamp == written_at

    def test_clearing_an_agent_forgets_the_content_of_a_path_it_was_the_last_to_write(self) -> None:
        tracker = FileActivityTracker()
        tracker.record_write("a", "/f.py", 20, 20, _numbered(30))
        tracker.record_write("b", "/g.py", 1, 1, _numbered(30))
        tracker.record_write("c", "/g.py", 5, 5, _numbered(30))

        tracker.clear_agent("a")
        tracker.clear_agent("b")

        assert set(tracker._contents) == {os.path.normpath("/g.py")}
        assert set(tracker._activities) == set(tracker._contents)

    def test_clearing_everything_forgets_every_content(self) -> None:
        tracker = FileActivityTracker()
        tracker.record_write("a", "/f.py", 20, 20, _numbered(30))

        tracker.clear()

        assert tracker._contents == {}
