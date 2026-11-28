"""Failed tests as GitHub Actions annotations, so a failure in CI can be read without the workflow log.

The log of a workflow run can be read only by someone signed in with access to the repository. The annotations of a
check run are public: the checks view of a commit shows them, and so does the API that anyone can call. Each failed test
becomes one annotation titled with its id and holding the end of its report, which is where the assertion message is.

[INPUT]
- pytest's terminal reporter (POS: the failures of the run, collected from every xdist worker)
- GITHUB_ACTIONS (POS: set by the runner; nothing is written anywhere else)

[OUTPUT]
- annotation: the workflow command that annotates one failed report
- pytest_terminal_summary: one annotation per failed test, up to what a step keeps

[POS]
Pytest plugin registered from `tests/conftest.py`. It only prints: a run outside GitHub Actions is unchanged.
"""

from __future__ import annotations

import os

import pytest

# GitHub keeps at most ten error annotations per step.
MAX_ANNOTATIONS = 10
# The end of a report, where pytest puts the assertion message; the start is the traceback.
MAX_MESSAGE_CHARS = 6000
_MAX_TITLE_CHARS = 250


def _escape(value: str, *, in_property: bool = False) -> str:
    """The escaping a workflow command needs: ``%`` and line breaks in the message, plus ``:`` and ``,`` in a property."""
    escaped = value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    if in_property:
        escaped = escaped.replace(":", "%3A").replace(",", "%2C")
    return escaped


def annotation(report: pytest.TestReport) -> str:
    """The ``::error`` workflow command for a failed report, pointing at the test's own file and line."""
    path, line, _ = report.location
    properties = (
        f"file={_escape(path, in_property=True)},"
        f"line={(line or 0) + 1},"
        f"title={_escape(report.nodeid[-_MAX_TITLE_CHARS:], in_property=True)}"
    )
    return f"::error {properties}::{_escape(report.longreprtext[-MAX_MESSAGE_CHARS:])}"


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    failed = [*terminalreporter.stats.get("failed", []), *terminalreporter.stats.get("error", [])]
    for report in failed[:MAX_ANNOTATIONS]:
        terminalreporter.write_line(annotation(report))
