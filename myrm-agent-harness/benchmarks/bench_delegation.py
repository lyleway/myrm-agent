"""Benchmark and self-test the delegation path against a scripted ACP agent.

Two questions a user of another agent host asks, answered with data anyone can rerun: how much does the host's layer add
to a delegated turn, and does a delegated session survive what real work does to it. The agent is
``_delegation_stub_agent.py``, which has no model: whatever is timed here is the host's own work, never the model's or
the agent's. Output is JSON; the exit code is 1 when a self-test fails.

    uv run --extra acp python benchmarks/bench_delegation.py [--rounds 10] [--warm-turns 100] [--approvals 100]

Metrics, in milliseconds (``agent_floor``, ``cold_turn`` and ``cold_turn_host_cpu`` repeat ``--rounds`` times, every
other sample is one turn):

- ``agent_floor``: the stub started and answering ``initialize`` over its stdio, spoken by hand: the time before any host
  code could matter;
- ``cold_turn``: a new pool, its first turn: start, handshake, session, prompt, streamed answer;
- ``cold_turn_host_cpu``: the CPU time this process spent on that same cold turn (the agent's is another process's).
  Wall time grows when the machine is busy and this does not, so it is the figure to compare between machines;
- ``warm_first_text`` and ``warm_turn``: a later turn on the live session, to the first text and to its end;
- ``approval_round_trip``: what the agent itself measures between asking permission and having the answer, with a broker
  that decides at once (the person's time is the host's to spend and is not counted).

The five self-tests are in ``_delegation_selftests.py``.

[INPUT]
- benchmarks/_delegation_kit.py (POS: drives turns on the scripted agent)
- benchmarks/_delegation_selftests.py (POS: the reliability tests)

[OUTPUT]
- measure: the six timing summaries
- main: CLI entrypoint printing them and the self-test verdicts with the environment they ran in

[POS]
Reproducible numbers behind the claims of ``toolkits/acp/ACP_SYSTEM.md`` (section 9). It reports and does not gate on a
timing, because a threshold on a wall-clock figure fails on a busy machine.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import os
import platform
import re
import statistics
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from _delegation_kit import HUNG_SECONDS, STUB, Allow, Turn, pool, run_turn
from _delegation_selftests import run_self_tests

from myrm_agent_harness import __version__

_ASK_ANSWER = re.compile(r"\[ask\] (?P<outcome>\S+) (?P<milliseconds>[\d.]+)")


@dataclass(frozen=True, slots=True)
class Summary:
    n: int
    median_ms: float
    p95_ms: float
    min_ms: float
    max_ms: float


def summarize(samples_ms: Sequence[float]) -> Summary:
    ordered = sorted(samples_ms)
    p95 = ordered[max(math.ceil(0.95 * len(ordered)) - 1, 0)]
    median = statistics.median(ordered)
    return Summary(len(ordered), round(median, 2), round(p95, 2), round(ordered[0], 2), round(ordered[-1], 2))


async def _agent_floor_s() -> float:
    """Seconds from starting the stub to its answer to ``initialize``, spoken over its stdio by hand."""
    started = time.perf_counter()
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        str(STUB),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    assert process.stdin is not None and process.stdout is not None
    process.stdin.write(b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":1}}\n')
    await process.stdin.drain()
    await asyncio.wait_for(process.stdout.readline(), HUNG_SECONDS)
    elapsed = time.perf_counter() - started
    process.stdin.close()
    await asyncio.wait_for(process.wait(), HUNG_SECONDS)
    return elapsed


def _approval_ms(turn: Turn) -> float:
    answer = _ASK_ANSWER.fullmatch(turn.text)
    if answer is None or answer["outcome"] != "selected":
        raise RuntimeError(f"the permission round trip did not end in an allow: {turn.text!r} {turn.error}")
    return float(answer["milliseconds"])


async def measure(workspace: Path, *, rounds: int, warm_turns: int, approvals: int) -> dict[str, Summary]:
    floor_ms: list[float] = []
    cold_ms: list[float] = []
    cold_cpu_ms: list[float] = []
    for _ in range(rounds):
        floor_ms.append(await _agent_floor_s() * 1000)
        async with pool() as runtime_pool:
            cpu_start = time.process_time()
            cold_ms.append((await run_turn(runtime_pool, "ping", workspace=workspace)).total_s * 1000)
            cold_cpu_ms.append((time.process_time() - cpu_start) * 1000)
    async with pool() as runtime_pool:
        await run_turn(runtime_pool, "warm up", workspace=workspace)
        warm = [await run_turn(runtime_pool, "ping", workspace=workspace) for _ in range(warm_turns)]
        asked = [
            await run_turn(runtime_pool, "/ask", workspace=workspace, permissions=Allow()) for _ in range(approvals)
        ]
    return {
        "agent_floor": summarize(floor_ms),
        "cold_turn": summarize(cold_ms),
        "cold_turn_host_cpu": summarize(cold_cpu_ms),
        "warm_first_text": summarize([(t.first_text_s or t.total_s) * 1000 for t in warm]),
        "warm_turn": summarize([t.total_s * 1000 for t in warm]),
        "approval_round_trip": summarize([_approval_ms(t) for t in asked]),
    }


def _load_average() -> list[float]:
    return [round(value, 1) for value in os.getloadavg()] if hasattr(os, "getloadavg") else []


def environment() -> dict[str, str | int | list[float]]:
    """What the numbers were taken on; the load tells a reader how much of the machine the run had to itself."""
    return {
        "harness": __version__,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "cpus": os.cpu_count() or 0,
        "load_average_start": _load_average(),
    }


def run(*, rounds: int, warm_turns: int, approvals: int) -> dict[str, object]:
    """The whole report: the environment, the timing summaries and the self-test verdicts."""

    async def everything() -> dict[str, object]:
        with tempfile.TemporaryDirectory(prefix="delegation-bench-workspace-") as workspace:
            folder = Path(workspace).resolve()
            summaries = await measure(folder, rounds=rounds, warm_turns=warm_turns, approvals=approvals)
            verdicts = await run_self_tests(folder)
        return {
            "environment": {**environment(), "load_average_end": _load_average()},
            "metrics": {name: asdict(summary) for name, summary in summaries.items()},
            "self_tests": [asdict(verdict) for verdict in verdicts],
        }

    return asyncio.run(everything())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rounds", type=int, default=10, help="cold starts and agent floors timed")
    parser.add_argument("--warm-turns", type=int, default=100, help="turns timed on a live session")
    parser.add_argument("--approvals", type=int, default=100, help="permission round trips timed")
    args = parser.parse_args(argv)
    # The self-tests kill agents and cut their lines on purpose, and the host logs each of those as the failure it is.
    logging.disable(logging.CRITICAL)
    report = run(rounds=args.rounds, warm_turns=args.warm_turns, approvals=args.approvals)
    print(json.dumps(report, indent=2))
    self_tests = report["self_tests"]
    assert isinstance(self_tests, list)
    return 0 if all(test["passed"] for test in self_tests) else 1


if __name__ == "__main__":
    raise SystemExit(main())
