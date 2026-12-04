"""Unit tests: how many workers ran at once, from the rows the server lists for a chat's subagents."""

from __future__ import annotations

from tests.support.worker_overlap import peak_overlap


def _run(started: float, ended: float) -> dict[str, object]:
    return {"completed_at": ended, "duration_seconds": ended - started}


def test_workers_that_ran_over_each_other_are_counted_together() -> None:
    assert peak_overlap([_run(0, 10), _run(1, 11), _run(2, 12)]) == 3


def test_a_worker_that_started_as_another_ended_does_not_overlap_it() -> None:
    assert peak_overlap([_run(0, 10), _run(10, 20)]) == 1


def test_workers_that_queued_behind_a_cap_never_exceed_it() -> None:
    # Two slots, four runs of ten seconds: the second pair starts when the first pair ends.
    assert peak_overlap([_run(0, 10), _run(0, 10), _run(10, 20), _run(10, 20)]) == 2


def test_a_worker_that_really_ran_beside_a_full_set_of_slots_is_counted() -> None:
    # Five runs share the slots for ten seconds, a sixth starts three seconds before the first of them ends.
    rows = [_run(0, 10), _run(0, 11), _run(0, 12), _run(0, 13), _run(0, 14), _run(7, 17)]

    assert peak_overlap(rows) == 6


def test_the_rounding_of_a_listed_duration_does_not_make_a_hand_over_an_overlap() -> None:
    # A run listed 36 microseconds before the run it replaced ended: the manager's hand-over, seen through a duration rounded to the
    # millisecond. The rows are those of a real turn of eight delegations over five slots.
    rows: list[dict[str, object]] = [
        {"completed_at": 1796327699.850493, "duration_seconds": 2.74},
        {"completed_at": 1796327699.9481652, "duration_seconds": 2.735},
        {"completed_at": 1796327700.215748, "duration_seconds": 3.046},
        {"completed_at": 1796327700.273185, "duration_seconds": 3.129},
        {"completed_at": 1796327700.4140701, "duration_seconds": 3.22},
        {"completed_at": 1796327702.908767, "duration_seconds": 2.692},
        {"completed_at": 1796327703.2245948, "duration_seconds": 3.371},
        {"completed_at": 1796327706.591129, "duration_seconds": 6.643},
    ]

    assert peak_overlap(rows, tolerance_sec=0) == 6
    assert peak_overlap(rows) == 5


def test_an_overlap_of_exactly_the_tolerance_is_not_counted_and_a_longer_one_is() -> None:
    assert peak_overlap([_run(0, 10), _run(9, 20)], tolerance_sec=1) == 1
    assert peak_overlap([_run(0, 10), _run(8, 20)], tolerance_sec=1) == 2


def test_a_run_shorter_than_the_tolerance_still_counts_as_a_run() -> None:
    assert peak_overlap([_run(10, 10.001)]) == 1
    assert peak_overlap([_run(0, 10), _run(5, 5.001)]) == 2


def test_a_worker_that_has_not_ended_and_a_row_without_a_duration_are_left_out() -> None:
    rows: list[dict[str, object]] = [
        _run(0, 10),
        {"status": "running"},
        {"completed_at": 12.0},
        {"duration_seconds": 3.0},
        {"completed_at": None, "duration_seconds": None},
    ]

    assert peak_overlap(rows) == 1


def test_no_rows_have_no_overlap() -> None:
    assert peak_overlap([]) == 0
