"""The texts the shadow git store exchanges with git: identifiers, the commit message, the diff output.

A snapshot outlives the version that wrote it, so what ``format_commit_message`` writes has to be read back by
``parse_commit_message`` field by field, and a message written by another version still has to read without raising.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from myrm_agent_harness.agent.file_snapshot.shadow_git_format import (
    format_commit_message,
    is_commit_id,
    parse_changes,
    parse_commit_message,
    project_hash,
)
from myrm_agent_harness.agent.file_snapshot.types import SnapshotTrigger


def test_project_hash_is_deterministic_and_sixteen_digits() -> None:
    assert project_hash("/tmp/ws") == project_hash("/tmp/ws")
    assert len(project_hash("/tmp/ws")) == 16


def test_project_hash_differs_between_paths() -> None:
    assert project_hash("/tmp/a") != project_hash("/tmp/b")


def test_project_hash_is_the_same_under_every_spelling_of_one_directory(tmp_path: Path) -> None:
    (tmp_path / "ws").mkdir()

    assert project_hash(str(tmp_path / "ws")) == project_hash(str(tmp_path / "ws" / "..") + "/ws")


def test_a_full_commit_id_is_recognised() -> None:
    assert is_commit_id("a" * 40)


@pytest.mark.parametrize("value", ["short", "g" * 40, "", "A" * 40, "a" * 41, "a" * 39])
def test_anything_else_is_no_commit_id(value: str) -> None:
    assert not is_commit_id(value)


def _written(trigger: SnapshotTrigger, description: str, metadata: dict[str, object] | None) -> list[str]:
    """The lines ``list_snapshots`` hands the parser: the commit message from its title line on."""
    message = format_commit_message(trigger, description, Path("/work/space"), 1234.5, metadata)
    return message.splitlines()


def test_a_message_reads_back_as_it_was_written() -> None:
    lines = _written(SnapshotTrigger.EXECUTE_TERMINAL, "ran a command", {"external_effects": ["database"], "n": 2})

    fields = parse_commit_message(lines)

    assert fields.trigger is SnapshotTrigger.EXECUTE_TERMINAL
    assert fields.description == "ran a command"
    assert fields.metadata == {"external_effects": ["database"], "n": 2}


def test_a_message_without_metadata_reads_as_empty_metadata() -> None:
    assert parse_commit_message(_written(SnapshotTrigger.MANUAL, "x", None)).metadata == {}


def test_an_empty_description_does_not_leak_the_title_prefix() -> None:
    fields = parse_commit_message(_written(SnapshotTrigger.WRITE_FILE, "", None))

    assert fields.description == ""


def test_a_description_that_holds_the_separator_is_kept_whole() -> None:
    assert parse_commit_message(_written(SnapshotTrigger.MANUAL, "a: b: c", None)).description == "a: b: c"


def test_the_message_records_the_workspace_and_the_time() -> None:
    lines = _written(SnapshotTrigger.MANUAL, "x", None)

    assert "working_dir=/work/space" in lines
    assert "timestamp=1234.5" in lines


def test_a_trigger_this_version_does_not_know_reads_as_manual() -> None:
    assert parse_commit_message(["trigger=from_a_later_version"]).trigger is SnapshotTrigger.MANUAL


@pytest.mark.parametrize("stored", ["metadata={broken", "metadata=[1, 2]", 'metadata="text"', "metadata=3"])
def test_metadata_that_is_no_json_object_reads_as_empty(stored: str) -> None:
    assert parse_commit_message([stored]).metadata == {}


def test_lines_the_parser_does_not_know_are_skipped() -> None:
    fields = parse_commit_message(["", "timestamp=1.0", "working_dir=/w", "free text"])

    assert fields == (SnapshotTrigger.MANUAL, "", {})


_NAME_STATUS = "M\ta.py\nA\tnew.txt\nD\tgone.txt\nR100\trenamed.txt"
_NUMSTAT = "3\t1\ta.py\n5\t0\tnew.txt\n0\t4\tgone.txt\n-\t-\tbin.dat"


def test_changes_carry_their_type_and_their_line_counts(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("x" * 7)
    (tmp_path / "new.txt").write_text("y" * 2)

    by_path = {change.path: change for change in parse_changes(_NAME_STATUS, _NUMSTAT, tmp_path)}

    assert by_path["a.py"].change_type == "modified"
    assert (by_path["a.py"].lines_added, by_path["a.py"].lines_deleted) == (3, 1)
    assert by_path["a.py"].new_size == 7
    assert by_path["new.txt"].change_type == "added"
    assert by_path["new.txt"].new_size == 2
    assert by_path["gone.txt"].change_type == "deleted"
    assert by_path["gone.txt"].new_size is None


def test_a_status_git_reports_beyond_added_deleted_modified_reads_as_modified(tmp_path: Path) -> None:
    by_path = {change.path: change for change in parse_changes(_NAME_STATUS, _NUMSTAT, tmp_path)}

    assert by_path["renamed.txt"].change_type == "modified"


def test_a_file_without_numstat_has_no_line_counts(tmp_path: Path) -> None:
    change = parse_changes("M\tno_stats.py", "", tmp_path)[0]

    assert (change.lines_added, change.lines_deleted) == (None, None)


def test_a_binary_file_has_no_line_counts(tmp_path: Path) -> None:
    change = parse_changes("M\tbin.dat", _NUMSTAT, tmp_path)[0]

    assert (change.lines_added, change.lines_deleted) == (None, None)


def test_a_file_that_is_gone_from_the_workspace_has_no_size(tmp_path: Path) -> None:
    assert parse_changes("A\tvanished.txt", "", tmp_path)[0].new_size is None


@pytest.mark.parametrize("name_status", ["", "\n", "malformed-line", "\nmalformed-line\n"])
def test_blank_and_malformed_name_status_lines_are_skipped(name_status: str, tmp_path: Path) -> None:
    assert parse_changes(name_status, _NUMSTAT, tmp_path) == []


def test_malformed_numstat_lines_are_skipped(tmp_path: Path) -> None:
    change = parse_changes("M\ta.py", "\nbad-line\twithout-tabs\n3\t1\ta.py", tmp_path)[0]

    assert (change.lines_added, change.lines_deleted) == (3, 1)
