"""Cost of the MCP path floor on calls of growing size, and what it decides about them.

[INPUT]
- agent.security.path_floor::path_floor_refusal (POS: the verdict on every path a call's parameters name)
- agent.security.types::PathPolicy (POS: the zones the floor judges against)
- .stats::quantile (POS: an observed value at a share of an ascending sequence)

[OUTPUT]
- FloorRow, measure_floor(): wall time (median, p95, max) and verdict of the floor on each workload

[POS]
The measured side of the floor's budget and segment limits. Workloads run against a real directory tree, because the floor
reads the file system. Times are what this machine does today, reported and never asserted; the verdicts are asserted by
the red-line suites, and the rows here only show which side of the budget each workload falls on.
"""

from __future__ import annotations

import statistics
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from myrm_agent_harness.agent.security.path_floor import path_floor_refusal
from myrm_agent_harness.agent.security.types import PathPolicy
from tests.performance.ptc_bench.stats import quantile

_ROUNDS = 25


@dataclass(frozen=True, slots=True)
class FloorRow:
    workload: str
    leaves: int  # texts in the call's parameters
    refused: bool
    reason: str
    median_ms: float
    p95_ms: float
    max_ms: float


def _deep(depth: int, leaf: str = "file.txt") -> str:
    return "/".join([*(f"d{i}" for i in range(depth)), leaf])


def _workloads(workspace: Path) -> dict[str, dict[str, object]]:
    return {
        "typical_one_path": {"path": "notes.txt", "query": "latest invoices", "limit": 10},
        "ten_paths": {"files": [f"src/module_{i}/file_{i}.txt" for i in range(10)]},
        "two_hundred_texts": {"items": [f"item {i}" if i % 2 else f"dir_{i}/name_{i}.txt" for i in range(200)]},
        "deep_60_segments": {"path": _deep(60)},
        "deep_120_segments": {"path": _deep(120)},
        "hook_behind_2060_segments": {"path": _deep(2060, ".git/hooks/pre-commit")},
        "budget_exhausted": {"files": [_deep(60, f"f{i}.txt") for i in range(40)]},
        "absolute_in_workspace": {"path": str(workspace / "notes.txt")},
    }


def _timed(call: Callable[[], object]) -> list[float]:
    samples: list[float] = []
    for _ in range(_ROUNDS):
        started = time.perf_counter()
        call()
        samples.append((time.perf_counter() - started) * 1000)
    return sorted(samples)


def _row(name: str, params: dict[str, object], policy: PathPolicy, workspace: Path) -> FloorRow:
    samples = _timed(partial(path_floor_refusal, params, policy, str(workspace)))
    refusal = path_floor_refusal(params, policy, str(workspace))
    return FloorRow(
        workload=name,
        leaves=_leaf_count(params),
        refused=refusal is not None,
        reason="" if refusal is None else refusal.message.removeprefix("Path policy violation: ")[:70],
        median_ms=round(statistics.median(samples), 3),
        p95_ms=round(quantile(samples, 0.95), 3),
        max_ms=round(samples[-1], 3),
    )


def measure_floor() -> list[FloorRow]:
    with tempfile.TemporaryDirectory(prefix="ptc_floor_") as scratch:
        workspace = Path(scratch).resolve() / "ws"
        workspace.mkdir()
        (workspace / "notes.txt").write_text("notes")
        policy = PathPolicy()
        return [_row(name, params, policy, workspace) for name, params in _workloads(workspace).items()]


def _leaf_count(value: object) -> int:
    if isinstance(value, dict):
        return sum(_leaf_count(item) for item in value.values())
    if isinstance(value, list):
        return sum(_leaf_count(item) for item in value)
    return 1
