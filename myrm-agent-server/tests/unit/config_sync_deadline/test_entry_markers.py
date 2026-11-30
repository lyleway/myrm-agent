"""Unit test: every scenario of the config-sync deadline E2E types a run marker of its own.

The backend's audit log keeps every applied write, and ``one_answered_write`` counts the rows that hold the marker it
typed. Two scenarios of one run that type the same marker would each count the other's row, so the later one fails with
two rows for one edit. The page shim recognises a marker only as ``jina-e2e-[a-z0-9]+``, so a step outside that alphabet
would never be found in a request. Steps are read from the source: a scenario that builds its step at run time would
escape the check, so a non-literal step is refused too.
"""

from __future__ import annotations

import ast
import re
from collections import defaultdict
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[2] / "e2e"
ENTRY_FILES = ("test_config_sync_deadline_chrome_e2e.py", "test_config_sync_frozen_backend_chrome_e2e.py")
_STEP = re.compile(r"[a-z0-9]+")


def _run_marker_calls() -> list[tuple[str, int, ast.expr]]:
    """Every ``run_marker(...)`` call in the E2E sources: the file, the line and the step argument."""
    calls: list[tuple[str, int, ast.expr]] = []
    for path in sorted(E2E_DIR.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "run_marker(" not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "run_marker":
                calls.append((path.name, node.lineno, (node.args or [kw.value for kw in node.keywords])[0]))
    return calls


def test_the_scan_reaches_both_entry_files() -> None:
    assert {file for file, _, _ in _run_marker_calls()} >= set(ENTRY_FILES)


def test_every_step_is_a_literal_the_page_shim_can_find() -> None:
    unreadable = [
        f"{file}:{line}"
        for file, line, step in _run_marker_calls()
        if not (isinstance(step, ast.Constant) and isinstance(step.value, str) and _STEP.fullmatch(step.value))
    ]

    assert not unreadable, f"run_marker needs a literal step of lowercase letters and digits: {unreadable}"


def test_no_two_calls_share_a_step() -> None:
    places: dict[str, list[str]] = defaultdict(list)
    for file, line, step in _run_marker_calls():
        if isinstance(step, ast.Constant) and isinstance(step.value, str):
            places[step.value].append(f"{file}:{line}")

    shared = {step: where for step, where in places.items() if len(where) > 1}

    assert not shared, f"these steps are typed by more than one call: {shared}"
