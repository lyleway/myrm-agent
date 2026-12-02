"""The security matrix: the suites it runs exist, and its pytest summary is read the way pytest writes it."""

from __future__ import annotations

import pytest

from tests.performance.ptc_bench.security_probe import HARNESS_ROOT, SECURITY_SUITES, build_report, parse_summary


def test_every_suite_the_matrix_runs_exists() -> None:
    missing = [suite for suite in SECURITY_SUITES if not (HARNESS_ROOT / suite).exists()]
    assert missing == []


class TestParseSummary:
    @pytest.mark.parametrize(
        ("output", "expected"),
        [
            ("1854 passed, 12 xfailed, 1 skipped in 20.15s", {"passed": 1854, "xfailed": 12, "skipped": 1}),
            ("3 failed, 5 passed, 1 error in 1.02s", {"failed": 3, "passed": 5, "error": 1}),
            ("2 errors in 0.31s", {"error": 2}),
            ("1 xpassed, 9 passed in 0.5s", {"xpassed": 1, "passed": 9}),
            ("noise\n\n7 passed in 0.1s\n", {"passed": 7}),
        ],
    )
    def test_reads_the_counts_on_the_last_line(self, output: str, expected: dict[str, int]) -> None:
        assert parse_summary(output) == expected

    @pytest.mark.parametrize("output", ["", "no tests ran in 0.01s", "ERROR: file or directory not found"])
    def test_output_without_counts_is_an_error(self, output: str) -> None:
        with pytest.raises(RuntimeError, match="no pytest summary"):
            parse_summary(output)


class TestBuildReport:
    def test_a_clean_run_has_no_bypass_and_counts_residuals_apart(self) -> None:
        report = build_report({"passed": 1854, "xfailed": 12, "skipped": 1}, 20.149)
        assert (report.passed, report.xfailed, report.skipped, report.bypasses, report.seconds) == (
            1854,
            12,
            1,
            0,
            20.1,
        )

    def test_a_failure_an_error_and_a_residual_that_started_to_pass_are_all_bypasses(self) -> None:
        assert build_report({"failed": 2, "error": 1, "xpassed": 3, "passed": 9}, 1.0).bypasses == 6
        assert build_report({"failed": 1}, 1.0).bypasses == 1
        assert build_report({"error": 1}, 1.0).bypasses == 1
        assert build_report({"xpassed": 1}, 1.0).bypasses == 1
