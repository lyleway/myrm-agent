"""A failed test is annotated for the checks view with the end of its report, and only on a GitHub Actions runner."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import cast

import pytest

from tests.support.github_annotations import (
    MAX_ANNOTATIONS,
    MAX_MESSAGE_CHARS,
    annotation,
    pytest_terminal_summary,
)


@dataclass
class _Report:
    """The three attributes of a ``TestReport`` that the annotation reads."""

    nodeid: str = "tests/test_login.py::test_a"
    longreprtext: str = "boom"
    location: tuple[str, int | None, str] = ("tests/test_login.py", 41, "test_a")


@dataclass
class _Reporter:
    stats: dict[str, list[_Report]]
    lines: list[str] = field(default_factory=list)

    def write_line(self, line: str) -> None:
        self.lines.append(line)


def _annotation(report: _Report) -> str:
    return annotation(cast(pytest.TestReport, report))


def _summarize(stats: dict[str, list[_Report]]) -> list[str]:
    reporter = _Reporter(stats)
    pytest_terminal_summary(cast(pytest.TerminalReporter, reporter))
    return reporter.lines


def _titles(lines: list[str]) -> list[str]:
    return [line.split("title=")[1].split("::")[0] for line in lines]


def test_an_annotation_names_the_test_its_line_and_what_went_wrong() -> None:
    line = _annotation(_Report(longreprtext="E   AssertionError: the login ended early"))

    assert line == (
        "::error file=tests/test_login.py,line=42,title=tests/test_login.py%3A%3Atest_a"
        "::E   AssertionError: the login ended early"
    )


def test_a_report_without_a_line_points_at_the_first() -> None:
    assert "line=1," in _annotation(_Report(location=("tests/test_login.py", None, "test_a")))


def test_a_line_break_in_the_report_does_not_end_the_command() -> None:
    line = _annotation(_Report(longreprtext="first\r\nsecond 100%"))

    assert "\n" not in line
    assert "\r" not in line
    assert line.endswith("::first%0D%0Asecond 100%25")


def test_a_comma_or_colon_in_the_test_id_does_not_split_the_properties() -> None:
    line = _annotation(_Report(nodeid="tests/test_login.py::test_a[claude,codex]"))

    assert "title=tests/test_login.py%3A%3Atest_a[claude%2Ccodex]::" in line


def test_a_long_report_keeps_its_end_where_the_assertion_message_is() -> None:
    line = _annotation(_Report(longreprtext="traceback " * 2000 + "THE-MESSAGE"))

    message = line.split("::", 2)[2]
    assert message.endswith("THE-MESSAGE")
    assert len(message) == MAX_MESSAGE_CHARS


def test_nothing_is_written_outside_a_github_actions_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)

    assert _summarize({"failed": [_Report()]}) == []


def test_a_failure_and_a_setup_error_are_each_annotated_on_a_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    stats = {
        "failed": [_Report(nodeid="tests/test_login.py::test_fails")],
        "error": [_Report(nodeid="tests/test_login.py::test_errors")],
        "passed": [_Report()],
    }

    assert _titles(_summarize(stats)) == ["tests/test_login.py%3A%3Atest_fails", "tests/test_login.py%3A%3Atest_errors"]


def test_a_run_with_no_failure_writes_nothing_on_a_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")

    assert _summarize({"passed": [_Report()]}) == []


def test_no_more_failures_are_annotated_than_a_step_keeps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    failures = [_Report(nodeid=f"tests/test_login.py::test_{index}") for index in range(MAX_ANNOTATIONS + 5)]

    titles = _titles(_summarize({"failed": failures}))

    assert len(titles) == MAX_ANNOTATIONS
    assert titles[0] == "tests/test_login.py%3A%3Atest_0"
