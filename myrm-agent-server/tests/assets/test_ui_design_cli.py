"""The ui-design skill's checker command: how the agent runs it from its own directory and what it gets back.

[INPUT]
- assets/prebuilt_skills/ui-design/scripts/check_ui_design.py, run in a child process the way a skill run starts it

[OUTPUT]
- Guard tests of the output formats, the exit codes and the files the command reads

[POS]
The rules are pinned in ``test_ui_design_checker.py``; this file pins the command around them: advisory by default, strict on
request, never walking dependency directories, and a failure to read anything is a different exit code from a finding.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from tests.support.ui_design_skill_script import SKILL_SCRIPTS

_SCRIPT = SKILL_SCRIPTS / "check_ui_design.py"
_FLAWED_PAGE = "<style>body{font-family:Inter,sans-serif}.x{animation:a 1s}</style><button>Go</button>\n"
_SOUND_PAGE = "<style>body{font-family:'Fraunces',serif}</style><p>Hello</p>\n"


def _run(tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(_SCRIPT), *args], cwd=tmp_path, capture_output=True, text=True, timeout=60, check=False
    )


def test_a_flawed_page_is_reported_line_by_line_without_failing_the_run(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text(_FLAWED_PAGE, encoding="utf-8")

    result = _run(tmp_path, "index.html")

    assert result.returncode == 0
    lines = result.stdout.splitlines()
    assert lines[0].startswith("index.html:1: [floor/reduced-motion]")
    assert lines[1].startswith("index.html:1: [finish/default-font]")
    assert lines[-1].startswith("2 finding(s). Advisory")


def test_strict_turns_a_finding_into_exit_code_one_and_a_sound_page_stays_zero(tmp_path: Path) -> None:
    (tmp_path / "flawed.html").write_text(_FLAWED_PAGE, encoding="utf-8")
    (tmp_path / "sound.html").write_text(_SOUND_PAGE, encoding="utf-8")

    assert _run(tmp_path, "--strict", "flawed.html").returncode == 1
    sound = _run(tmp_path, "--strict", "sound.html")
    assert sound.returncode == 0
    assert sound.stdout.strip() == "No findings."


def test_json_output_lists_each_finding_with_its_tier_and_tell(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text(_FLAWED_PAGE, encoding="utf-8")

    findings = json.loads(_run(tmp_path, "--json", "index.html").stdout)

    assert [(item["rule"], item["tier"], item["tell"]) for item in findings] == [
        ("reduced-motion", "floor", None),
        ("default-font", "finish", 4),
    ]
    assert all(item["path"] == "index.html" and item["line"] == 1 and item["advice"] for item in findings)


def test_a_directory_is_walked_for_sources_without_entering_dependency_directories(tmp_path: Path) -> None:
    (tmp_path / "src" / "pages").mkdir(parents=True)
    (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pages" / "home.html").write_text(_FLAWED_PAGE, encoding="utf-8")
    (tmp_path / "node_modules" / "pkg" / "vendor.html").write_text(_FLAWED_PAGE, encoding="utf-8")
    (tmp_path / "src" / "notes.txt").write_text(_FLAWED_PAGE, encoding="utf-8")

    result = _run(tmp_path, "--json", ".")

    assert {item["path"] for item in json.loads(result.stdout)} == {str(Path(".") / "src" / "pages" / "home.html")}


def test_nothing_to_read_is_exit_code_two_not_a_clean_bill(tmp_path: Path) -> None:
    (tmp_path / "huge.html").write_text("<p>" + "x" * 1_100_000 + "</p>", encoding="utf-8")
    (tmp_path / "empty").mkdir()

    for target in ("empty", "huge.html", "missing.txt"):
        result = _run(tmp_path, target)
        assert result.returncode == 2, target
        assert "No supported source files found." in result.stderr

    unreadable = _run(tmp_path, "missing.html")
    assert unreadable.returncode == 2
    assert "Cannot read sources" in unreadable.stderr
