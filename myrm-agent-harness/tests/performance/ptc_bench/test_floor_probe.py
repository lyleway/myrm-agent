"""The floor workloads fall on the sides of the call budget they are named for."""

from __future__ import annotations

from tests.performance.ptc_bench.floor_probe import FloorRow, measure_floor


def _by_name() -> dict[str, FloorRow]:
    return {row.workload: row for row in measure_floor()}


def test_ordinary_calls_pass_and_the_budget_and_hook_cases_are_refused() -> None:
    rows = _by_name()
    for name in (
        "typical_one_path",
        "ten_paths",
        "two_hundred_texts",
        "deep_60_segments",
        "deep_120_segments",
        "absolute_in_workspace",
    ):
        assert not rows[name].refused, name
    assert rows["hook_behind_2060_segments"].refused
    assert rows["budget_exhausted"].refused
    assert "too large" in rows["budget_exhausted"].reason


def test_every_row_carries_ordered_times_and_the_size_of_its_call() -> None:
    for row in _by_name().values():
        assert 0 <= row.median_ms <= row.p95_ms <= row.max_ms
        assert row.leaves >= 1
