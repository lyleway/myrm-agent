"""The statistics a benchmark verdict rests on: interval, paired difference, comparison design, quantile."""

from __future__ import annotations

import pytest

from tests.performance.ptc_bench.stats import (
    MAX_CONFIRMATORY,
    Comparison,
    check_comparisons,
    paired_difference,
    quantile,
    wilson_interval,
)


class TestWilsonInterval:
    @pytest.mark.parametrize(
        ("successes", "runs", "low", "high"),
        [(8, 10, 0.4902, 0.9433), (0, 10, 0.0, 0.2775), (10, 10, 0.7225, 1.0), (50, 100, 0.4038, 0.5962)],
    )
    def test_matches_the_published_score_interval(self, successes: int, runs: int, low: float, high: float) -> None:
        interval = wilson_interval(successes, runs)
        assert interval.low == pytest.approx(low, abs=1e-3)
        assert interval.high == pytest.approx(high, abs=1e-3)

    def test_more_runs_give_a_narrower_interval(self) -> None:
        few, many = wilson_interval(8, 10), wilson_interval(80, 100)
        assert many.high - many.low < few.high - few.low

    def test_stays_inside_zero_and_one(self) -> None:
        for successes in (0, 1, 9, 10):
            interval = wilson_interval(successes, 10)
            assert 0.0 <= interval.low <= interval.high <= 1.0

    @pytest.mark.parametrize(("successes", "runs"), [(1, 0), (-1, 5), (6, 5)])
    def test_refuses_counts_that_cannot_happen(self, successes: int, runs: int) -> None:
        with pytest.raises(ValueError):
            wilson_interval(successes, runs)


class TestPairedDifference:
    def test_sign_is_candidate_minus_baseline(self) -> None:
        result = paired_difference([1.0, 2.0, 3.0, 4.0], [2.0, 3.0, 4.0, 5.0])
        assert result.mean == pytest.approx(1.0)
        assert result.tasks == 4

    def test_a_constant_shift_has_a_degenerate_interval_that_excludes_zero(self) -> None:
        result = paired_difference([1.0, 2.0, 3.0], [0.0, 1.0, 2.0])
        assert (result.interval.low, result.interval.high) == (-1.0, -1.0)
        assert result.excludes_zero

    def test_noise_around_zero_includes_zero(self) -> None:
        baseline = [0.0] * 8
        candidate = [1.0, -1.0] * 4
        result = paired_difference(baseline, candidate)
        assert result.mean == pytest.approx(0.0)
        assert result.interval.low < 0 < result.interval.high
        assert not result.excludes_zero

    def test_the_interval_is_a_95_percent_interval_of_the_mean_of_whole_tasks(self) -> None:
        # Fifty tasks gain 1 and fifty lose 1: the mean has standard error 0.1, so its 95% interval is about +-0.196.
        result = paired_difference([0.0] * 100, [1.0, -1.0] * 50)
        assert result.mean == pytest.approx(0.0)
        assert result.interval.high == pytest.approx(0.196, abs=0.025)
        assert result.interval.low == pytest.approx(-0.196, abs=0.025)

    def test_a_lower_confidence_gives_a_narrower_interval(self) -> None:
        baseline, candidate = [0.0] * 100, [1.0, -1.0] * 50
        wide = paired_difference(baseline, candidate, confidence=0.95)
        narrow = paired_difference(baseline, candidate, confidence=0.80)
        assert narrow.interval.high - narrow.interval.low < wide.interval.high - wide.interval.low

    def test_the_same_seed_gives_the_same_interval(self) -> None:
        baseline, candidate = [0.1, 0.4, 0.2, 0.9, 0.3], [0.2, 0.3, 0.6, 0.8, 0.5]
        assert paired_difference(baseline, candidate, seed=7) == paired_difference(baseline, candidate, seed=7)

    def test_the_interval_brackets_the_mean(self) -> None:
        result = paired_difference([0.0, 1.0, 0.0, 1.0, 0.0, 1.0], [1.0, 1.0, 0.0, 1.0, 1.0, 1.0])
        assert result.interval.low <= result.mean <= result.interval.high

    def test_arms_that_cover_different_tasks_are_refused(self) -> None:
        with pytest.raises(ValueError):
            paired_difference([1.0, 2.0], [1.0])

    def test_no_tasks_is_refused(self) -> None:
        with pytest.raises(ValueError):
            paired_difference([], [])


class TestComparisonDesign:
    def test_two_confirmatory_comparisons_are_allowed_beside_exploratory_ones(self) -> None:
        check_comparisons(
            [
                Comparison("auto", "off", confirmatory=True),
                Comparison("only", "off", confirmatory=True),
                Comparison("only", "auto"),
            ]
        )

    def test_a_third_confirmatory_comparison_is_refused(self) -> None:
        design = [Comparison(f"arm{i}", "off", confirmatory=True) for i in range(MAX_CONFIRMATORY + 1)]
        with pytest.raises(ValueError, match="confirmatory"):
            check_comparisons(design)

    def test_an_arm_against_itself_is_refused(self) -> None:
        with pytest.raises(ValueError, match="itself"):
            check_comparisons([Comparison("auto", "auto")])


class TestQuantile:
    def test_nearest_rank_returns_an_observed_value(self) -> None:
        values = [1.0, 2.0, 4.0, 8.0, 16.0]
        assert quantile(values, 0.5) == 4.0
        assert quantile(values, 0.95) == 16.0
        assert quantile(values, 0.0) == 1.0

    def test_a_full_share_clamps_to_the_last_value(self) -> None:
        assert quantile([3.0, 5.0], 1.0) == 5.0
