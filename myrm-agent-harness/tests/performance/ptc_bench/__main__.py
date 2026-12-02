"""Command line of the PTC benchmark: ``python -m tests.performance.ptc_bench {offline,e2e,drift}``.

[INPUT]
- .offline::run_offline, .e2e::run_e2e, .drift::load_samples, build_drift (POS: the three measurements)
- .report_text (POS: the tables printed)

[OUTPUT]
- main(): runs one subcommand, prints its tables and, with ``--json``, writes the whole report

[POS]
Run from the harness root with the harness importable. ``offline`` needs nothing but this machine; ``drift`` reads a JSONL
export of ``tokenEconomics.turn_context``; ``e2e`` spends money, so it runs only the executor the caller names and the
prices the caller states, and appends every finished run to ``--records`` so an interrupted run loses nothing already paid for.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import logging
import sys
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import cast

from tests.performance.ptc_bench.arms import Arm, parse_arms
from tests.performance.ptc_bench.drift import build_drift, load_samples
from tests.performance.ptc_bench.e2e import run_e2e
from tests.performance.ptc_bench.e2e_types import AgentExecutor, BenchTask, Pricing, RunRecord
from tests.performance.ptc_bench.offline import run_offline
from tests.performance.ptc_bench.report_text import render_drift, render_e2e, render_offline
from tests.performance.ptc_bench.stats import Comparison

type ExecutorFactory = Callable[[], AgentExecutor]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tests.performance.ptc_bench")
    commands = parser.add_subparsers(dest="command", required=True)

    offline = commands.add_parser("offline", help="zero-cost measurements on this machine")
    offline.add_argument("--no-security", action="store_true", help="skip the red-line suites")

    e2e = commands.add_parser("e2e", help="paid end-to-end comparison of the routing arms")
    e2e.add_argument("--tasks", type=Path, required=True, help='JSON list of {"id", "prompt", "expected"}')
    e2e.add_argument("--executor", required=True, help="module:factory returning an AgentExecutor")
    e2e.add_argument("--pricing", required=True, help="USD per million tokens: input,cached_input,output[,cache_write]")
    e2e.add_argument("--arms", default="off,auto,only")
    e2e.add_argument("--repeats", type=int, default=3)
    e2e.add_argument(
        "--compare", action="append", default=[], metavar="CANDIDATE:BASELINE", help="exploratory comparison"
    )
    e2e.add_argument(
        "--confirm",
        action="append",
        default=[],
        metavar="CANDIDATE:BASELINE",
        help="confirmatory comparison (at most 2)",
    )
    e2e.add_argument("--records", type=Path, help="append each finished run here as one JSON line")

    drift = commands.add_parser("drift", help="provider tokens per local token from online wire samples")
    drift.add_argument("samples", type=Path, help="JSONL of tokenEconomics.turn_context objects, - for stdin")
    drift.add_argument("--min-samples", type=int, default=30)

    for command in (offline, e2e, drift):
        command.add_argument("--json", type=Path, help="write the whole report here")
    return parser


def _pair(text: str, *, confirmatory: bool) -> Comparison:
    candidate, separator, baseline = text.partition(":")
    if not separator or not candidate or not baseline:
        raise ValueError(f"comparison must read CANDIDATE:BASELINE, got {text!r}")
    return Comparison(candidate, baseline, confirmatory)


def _pricing(text: str) -> Pricing:
    prices = [float(part) for part in text.split(",")]
    if len(prices) not in (3, 4):
        raise ValueError("pricing needs input,cached_input,output and optionally cache_write")
    return Pricing(*prices)


def _executor(spec: str) -> AgentExecutor:
    module, _, name = spec.partition(":")
    if not module or not name:
        raise ValueError(f"executor must read module:factory, got {spec!r}")
    factory = cast(ExecutorFactory, getattr(importlib.import_module(module), name))
    return factory()


def _tasks(path: Path) -> list[BenchTask]:
    return [
        BenchTask(item["id"], item["prompt"], item.get("expected", ""))
        for item in json.loads(path.read_text(encoding="utf-8"))
    ]


@contextmanager
def _quiet_logs() -> Iterator[None]:
    """The production generators and the search engine log every call; a report must not drown in them."""
    previous = logging.root.manager.disable
    logging.disable(logging.WARNING)
    try:
        yield
    finally:
        logging.disable(previous)


def _write_json(path: Path | None, payload: dict[str, object]) -> None:
    if path is not None:
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


async def _e2e(args: argparse.Namespace) -> str:
    arms: Sequence[Arm] = parse_arms(args.arms)
    comparisons = [_pair(text, confirmatory=False) for text in args.compare] + [
        _pair(text, confirmatory=True) for text in args.confirm
    ]
    if not comparisons:
        comparisons = [Comparison(arm.value, arms[0].value) for arm in arms[1:]]
    sink = args.records.open("a", encoding="utf-8") if args.records else None

    def record(run: RunRecord) -> None:
        if sink is not None:
            sink.write(json.dumps(asdict(run)) + "\n")
            sink.flush()

    try:
        report = await run_e2e(
            _tasks(args.tasks),
            arms,
            _executor(args.executor),
            pricing=_pricing(args.pricing),
            repeats=args.repeats,
            comparisons=comparisons,
            on_run=record,
        )
    finally:
        if sink is not None:
            sink.close()
    _write_json(args.json, asdict(report))
    return render_e2e(report)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "offline":
        with _quiet_logs():
            offline = asyncio.run(run_offline(security=not args.no_security))
        _write_json(args.json, asdict(offline))
        print(render_offline(offline))
    elif args.command == "e2e":
        print(asyncio.run(_e2e(args)))
    else:
        lines: Iterable[str] = (
            sys.stdin if str(args.samples) == "-" else args.samples.read_text(encoding="utf-8").splitlines()
        )
        drift = build_drift(load_samples(lines), min_samples=args.min_samples)
        _write_json(args.json, asdict(drift))
        print(render_drift(drift))
    return 0


if __name__ == "__main__":
    sys.exit(main())
