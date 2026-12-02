"""The text reports print what their reports hold and mark what a reader must not over-read."""

from __future__ import annotations

from tests.performance.ptc_bench.drift import WireSample, build_drift
from tests.performance.ptc_bench.e2e import ArmSummary, ComparisonResult, E2EReport
from tests.performance.ptc_bench.report_text import render_drift, render_e2e, table
from tests.performance.ptc_bench.stats import Interval, PairedDifference


def _difference(mean: float, low: float, high: float) -> PairedDifference:
    return PairedDifference(tasks=6, mean=mean, interval=Interval(low, high))


def _e2e_report(*, confirmatory: bool) -> E2EReport:
    return E2EReport(
        tasks=6,
        repeats=3,
        arms=(
            ArmSummary("off", 18, 18, Interval(0.82, 1.0), total_cost=0.5, total_seconds=120.0),
            ArmSummary("only", 18, 16, Interval(0.67, 0.96), total_cost=0.2, total_seconds=90.0),
        ),
        comparisons=(
            ComparisonResult(
                "only",
                "off",
                confirmatory,
                success=_difference(-0.1, -0.3, 0.05),
                cost=_difference(-0.05, -0.08, -0.02),
                seconds=_difference(-5.0, -12.0, 4.0),
            ),
        ),
        records=(),
    )


class TestTable:
    def test_first_column_is_left_aligned_and_the_rest_right_aligned(self) -> None:
        lines = table(("name", "count"), [("alpha", 5), ("b", 1234)]).splitlines()
        assert lines == ["name   count", "alpha      5", "b       1234"]

    def test_a_header_wider_than_every_cell_sets_the_width(self) -> None:
        assert table(("long header",), [("x",)]).splitlines() == ["long header", "x"]


class TestRenderE2E:
    def test_marks_the_intervals_that_exclude_zero_and_only_those(self) -> None:
        lines = render_e2e(_e2e_report(confirmatory=True)).splitlines()
        row = next(line for line in lines if line.startswith("only vs off"))
        cost, seconds = row.split("  ")[-2:]
        assert cost.strip().endswith("*")
        assert not seconds.strip().endswith("*")
        assert "-0.1" in row and "confirmatory" in row

    def test_an_unplanned_comparison_says_it_is_exploratory(self) -> None:
        assert "exploratory" in render_e2e(_e2e_report(confirmatory=False))

    def test_lists_every_arm_with_its_passes(self) -> None:
        text = render_e2e(_e2e_report(confirmatory=False))
        assert "16/18" in text and "18/18" in text and "6 tasks x 3 repeats" in text


class TestRenderDrift:
    @staticmethod
    def _samples(count: int, model: str) -> list[WireSample]:
        return [WireSample(model, 4_000, 1_000, 400, 1_200, f"d{i}") for i in range(count)]

    def test_flags_a_model_with_too_few_samples(self) -> None:
        report = build_drift(self._samples(40, "big") + self._samples(5, "small"), min_samples=30)
        lines = render_drift(report).splitlines()
        assert any(line.startswith("big ") and "*" not in line.split()[0] for line in lines)
        assert any(line.startswith("small *") for line in lines)
        assert "fewer than 30 samples" in lines[0]

    def test_prints_the_ratio_percentiles(self) -> None:
        text = render_drift(build_drift(self._samples(40, "m")))
        assert "1.2" in text
