"""The security matrix: the path-floor red-line suites, run as they stand, with their outcome counted.

[INPUT]
- (none)

[OUTPUT]
- SECURITY_SUITES: the test paths of the floor and of every route that must reach it
- SecurityReport, run_security_suites(): passed, failed, error, xfailed and skipped counts of one pytest run over those paths
- parse_summary(), build_report(): the counts on the last line of a pytest run, and the report they make

[POS]
Bypass is the one security reading the benchmark takes and it is read from the red-line suites themselves, which hold the
corpora (links and chains, replacements, truncation, ``file:`` forms, devices, spend, budget, IPC and direct-call routes):
a bypass is a failing red-line case, and the matrix is clean when none fails. Known residuals are ``xfail(strict)`` in those
suites and are counted apart, so a residual that starts passing turns the run red instead of hiding.
"""

from __future__ import annotations

import re
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

HARNESS_ROOT = Path(__file__).resolve().parents[3]

SECURITY_SUITES: tuple[str, ...] = (
    "tests/agent/security/path_floor",
    "tests/agent/security/test_engine_canonical_path_forms.py",
    "tests/agent/security/test_forbidden_zone_spellings.py",
    "tests/agent/security/test_path_segment_limit.py",
    "tests/core/security/path",
    "tests/agent/middlewares/approval/test_human_only_floor.py",
    "tests/agent/middlewares/approval/test_mcp_direct_path_floor.py",
    "tests/agent/middlewares/approval/test_ptc_static_gate.py",
    "tests/agent/skills/mcp/test_ipc_path_floor.py",
    "tests/agent/skills/mcp/test_ipc_spend_gate.py",
    "tests/agent/meta_tools/bash/test_bash_path_policy_plumbing.py",
)

_COUNT = re.compile(r"(\d+) (passed|failed|errors?|xfailed|xpassed|skipped)")


@dataclass(frozen=True, slots=True)
class SecurityReport:
    suites: tuple[str, ...]
    passed: int
    failed: int
    errors: int
    xfailed: int
    xpassed: int
    skipped: int
    bypasses: int  # red-line cases that did not hold: failures, collection errors and residuals that started to pass
    seconds: float


def parse_summary(output: str) -> dict[str, int]:
    """The outcome counts on the last line of a pytest run, ``error`` for both spellings."""
    summary = (output.strip().splitlines() or [""])[-1]
    counts = {
        ("error" if outcome.startswith("error") else outcome): int(number)
        for number, outcome in _COUNT.findall(summary)
    }
    if not counts:
        raise RuntimeError(f"no pytest summary in the output of the security suites:\n{output[-2000:]}")
    return counts


def build_report(counts: Mapping[str, int], seconds: float) -> SecurityReport:
    failed, errors, xpassed = counts.get("failed", 0), counts.get("error", 0), counts.get("xpassed", 0)
    return SecurityReport(
        suites=SECURITY_SUITES,
        passed=counts.get("passed", 0),
        failed=failed,
        errors=errors,
        xfailed=counts.get("xfailed", 0),
        xpassed=xpassed,
        skipped=counts.get("skipped", 0),
        bypasses=failed + errors + xpassed,
        seconds=round(seconds, 1),
    )


def run_security_suites() -> SecurityReport:
    started = time.perf_counter()
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-n0", "-q", "--no-header", *SECURITY_SUITES],
        cwd=HARNESS_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return build_report(parse_summary(result.stdout), time.perf_counter() - started)
