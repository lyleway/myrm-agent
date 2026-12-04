"""``executor_utils`` decides which files an execution reports and which line of an error the caller sees.

A file is left out of the report when its whole name is one of the sandbox's own (the wrapper script, the user code
file, the workspace metadata, compiled bytecode). A user file that only contains such a name stays in, because the
artifact processor behind the scanner judges the same name by the same rule and keeps it. An error shrinks to the
line that names the failure: the ``MCPError:`` tail when there is one, otherwise the last ``Type: message`` line that
is not a traceback frame.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from myrm_agent_harness.agent.artifacts import filters as registry_filters
from myrm_agent_harness.toolkits.code_execution.executors.common.executor_utils import (
    IGNORED_ARTIFACT_PATTERNS,
    extract_short_error,
    should_filter_skill_resource,
    should_ignore_artifact,
)
from myrm_agent_harness.toolkits.code_execution.executors.common.file_scanner import LocalFilesScanner

_SANDBOX_FILES = [
    "_metadata.json",
    ".DS_Store",
    "__pycache__",
    ".git",
    ".gitignore",
    "run.py",
    "user_code.py",
    "mod.pyc",
]
_USER_FILES_NAMING_A_SANDBOX_FILE = [
    "autorun.py",
    "pyrun.py",
    "run.py.bak",
    "video_metadata.json",
    "_metadata.json.old",
    "my_user_code.py",
    "user_code.py.bak",
    "notes.gitignore",
    "mod.pyc.txt",
    "pyc",
]
_UNRELATED_FILES = ["report.pdf", "output.txt", "chart.png"]
_SKILL_CASES: list[tuple[str | Path, bool]] = [
    (".claude/skills/pdf/run.py", True),
    (Path(".claude") / "skills" / "notes.md", True),
    (".claude/settings.json", False),
    ("output/.claude/skills/x.py", False),
    ("skills/pdf/run.py", False),
    (".claude", False),
    ("report.pdf", False),
]


@pytest.mark.parametrize("name", _SANDBOX_FILES)
def test_a_sandbox_file_is_ignored(name: str) -> None:
    assert should_ignore_artifact(name) is True


@pytest.mark.parametrize("name", [*_USER_FILES_NAMING_A_SANDBOX_FILE, *_UNRELATED_FILES])
def test_a_user_file_is_kept(name: str) -> None:
    """Including a file whose name only contains a sandbox name, such as ``autorun.py``."""
    assert should_ignore_artifact(name) is False


@pytest.mark.parametrize(("path", "filtered"), _SKILL_CASES)
def test_only_the_workspace_root_skill_directory_is_a_skill_resource(path: str | Path, filtered: bool) -> None:
    assert should_filter_skill_resource(path) is filtered


def test_the_scanner_and_the_artifact_processor_share_one_rule() -> None:
    """A file the scanner reports must not be dropped a stage later, and a file it drops must not be wanted later."""
    assert IGNORED_ARTIFACT_PATTERNS == registry_filters.IGNORED_ARTIFACT_PATTERNS
    for name in [*_SANDBOX_FILES, *_USER_FILES_NAMING_A_SANDBOX_FILE, *_UNRELATED_FILES]:
        assert should_ignore_artifact(name) == registry_filters.should_ignore_artifact(name), name
    for path, _ in _SKILL_CASES:
        assert should_filter_skill_resource(path) == registry_filters.should_filter_skill_resource(path), path


@pytest.mark.asyncio
async def test_the_scanner_reports_a_user_file_that_only_contains_a_sandbox_name(tmp_path: Path) -> None:
    kept = ["autorun.py", "video_metadata.json", "report.pdf"]
    dropped = ["run.py", "user_code.py", "_metadata.json", "mod.pyc"]
    for name in [*kept, *dropped]:
        (tmp_path / name).write_text("x", encoding="utf-8")

    reported = {Path(path).name for path in await LocalFilesScanner().scan(time.time() - 1.0, tmp_path)}

    assert set(kept) <= reported
    assert not reported & set(dropped)


@pytest.mark.parametrize("error", [None, ""])
def test_no_error_stays_none(error: str | None) -> None:
    assert extract_short_error(error) is None


def test_an_mcp_error_is_shown_from_its_marker_onwards() -> None:
    error = (
        'Traceback (most recent call last):\n  File "x.py", line 1\nMCPError: tool search failed: timeout\nretry later'
    )

    assert extract_short_error(error) == "MCPError: tool search failed: timeout\nretry later"


def test_an_mcp_error_is_capped_at_1000_characters() -> None:
    tail = "MCPError: " + "x" * 2000

    assert extract_short_error("head " + tail) == tail[:1000]


def test_a_traceback_shrinks_to_its_exception_line() -> None:
    error = (
        "Traceback (most recent call last):\n"
        '  File "/tmp/run.py", line 12, in <module>\n'
        "    result = compute()\n"
        '  File "/tmp/run.py", line 5, in compute\n'
        "    return 1 / 0\n"
        "ZeroDivisionError: division by zero\n"
    )

    assert extract_short_error(error) == "ZeroDivisionError: division by zero"


def test_a_frame_line_with_a_colon_is_not_taken_for_the_exception() -> None:
    error = 'ValueError: bad input\n  File "a.py", line 3: step\n  in handler: retry'

    assert extract_short_error(error) == "ValueError: bad input"


def test_an_error_without_a_typed_line_shows_its_last_line() -> None:
    assert extract_short_error("boom\nfailed hard\n") == "failed hard"


def test_an_exception_line_is_capped_at_1000_characters() -> None:
    line = "ValueError: " + "y" * 2000

    assert extract_short_error(line) == line[:1000]


def test_the_last_line_fallback_is_capped_at_1000_characters() -> None:
    assert extract_short_error("z" * 2000) == "z" * 1000


def test_an_error_of_only_blank_lines_is_returned_whole() -> None:
    assert extract_short_error("  \n \n ") == "  \n \n "
