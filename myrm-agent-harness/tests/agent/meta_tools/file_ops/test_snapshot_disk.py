"""The on-disk form of a message's snapshots: writers add rows and never replace each other's."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from myrm_agent_harness.agent.file_snapshot.sealed_io import CORRUPTED_DIR_NAME
from myrm_agent_harness.agent.meta_tools.file_ops.observers import snapshot_disk
from myrm_agent_harness.agent.meta_tools.file_ops.observers.snapshot_disk import (
    SnapshotRow,
    merge_rows,
    message_file,
    read_rows,
    session_dir,
)


def _row(path: str, timestamp: float, original: str | None = "text", operation: str = "modify") -> SnapshotRow:
    return {"path": path, "operation": operation, "original_content": original, "timestamp": timestamp}


def _paths(target: Path) -> list[str]:
    return [row["path"] for row in read_rows(target)]


@pytest.fixture
def target(tmp_path: Path) -> Path:
    return message_file(str(tmp_path), "session", "message")


def test_snapshot_files_live_under_the_snapshot_directory_of_the_workspace(tmp_path: Path) -> None:
    assert session_dir(str(tmp_path), "s1") == tmp_path / ".myrm" / "snapshots" / "s1"
    assert message_file(str(tmp_path), "s1", "m1") == tmp_path / ".myrm" / "snapshots" / "s1" / "m1.json"


def test_a_file_that_is_not_there_holds_no_rows(target: Path) -> None:
    assert read_rows(target) == []


def test_the_first_merge_creates_the_file_with_every_row_and_its_skip_reason(target: Path) -> None:
    skipped: SnapshotRow = {
        "path": "/big.py",
        "operation": "modify",
        "original_content": None,
        "timestamp": 3.0,
        "skip_reason": "file_too_large",
    }
    rows = [_row("/a.py", 1.0), _row("/b.py", 2.0, None, "create"), skipped]

    merge_rows(target, rows)

    assert read_rows(target) == rows


def test_a_merge_adds_to_the_rows_that_are_held_and_never_replaces_them(target: Path) -> None:
    merge_rows(target, [_row("/a.py", 1.0)])
    merge_rows(target, [_row("/b.py", 2.0)])

    assert _paths(target) == ["/a.py", "/b.py"]


def test_a_row_that_is_merged_twice_is_kept_once(target: Path) -> None:
    row = _row("/a.py", 1.0)
    merge_rows(target, [row])
    merge_rows(target, [row, _row("/b.py", 2.0)])

    assert _paths(target) == ["/a.py", "/b.py"]


def test_a_path_keeps_only_its_earliest_row_whichever_row_is_written_first(target: Path) -> None:
    merge_rows(target, [_row("/a.py", 2.0, "after the first call")])
    merge_rows(target, [_row("/a.py", 1.0, "before the turn")])
    merge_rows(target, [_row("/a.py", 3.0, "after the second call")])

    assert [row["original_content"] for row in read_rows(target)] == ["before the turn"]


def test_rows_are_listed_in_the_order_they_happened_whoever_wrote_them_first(target: Path) -> None:
    merge_rows(target, [_row("/late.py", 5.0)])
    merge_rows(target, [_row("/early.py", 1.0)])

    assert _paths(target) == ["/early.py", "/late.py"]


def test_a_damaged_file_is_set_aside_and_replaced_by_the_new_rows(target: Path) -> None:
    target.parent.mkdir(parents=True)
    target.write_text("not a sealed file", encoding="utf-8")

    merge_rows(target, [_row("/a.py", 1.0)])

    assert _paths(target) == ["/a.py"]
    assert list((target.parent / CORRUPTED_DIR_NAME).iterdir())


def test_writers_that_merge_at_the_same_time_keep_every_row(target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    held_rows = snapshot_disk.read_rows

    def slow_read_rows(path: Path) -> list[SnapshotRow]:
        rows = held_rows(path)
        time.sleep(0.01)  # keeps a writer between its read and its write long enough for the others to arrive
        return rows

    monkeypatch.setattr(snapshot_disk, "read_rows", slow_read_rows)
    writers = [threading.Thread(target=merge_rows, args=(target, [_row(f"/f{n}.py", float(n))])) for n in range(16)]
    for writer in writers:
        writer.start()
    for writer in writers:
        writer.join()

    assert sorted(held_rows(target), key=lambda row: row["timestamp"]) == [
        _row(f"/f{n}.py", float(n)) for n in range(16)
    ]
