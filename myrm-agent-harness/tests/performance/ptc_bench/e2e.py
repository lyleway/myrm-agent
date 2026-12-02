"""The slim end-to-end benchmark: success rate, cache-weighted cost and time per arm, compared task by task.

[INPUT]
- .e2e_types::AgentExecutor, BenchTask, Pricing, RunRecord (POS: the executor contract and the records of a run)
- .arms::Arm, routing_arm (POS: the arm switch of the benchmark process)
- .stats::wilson_interval, paired_difference, check_comparisons, Comparison (POS: the statistics a verdict rests on)

[OUTPUT]
- ArmSummary, ComparisonResult, E2EReport: the figures of a run
- run_e2e(): run every task under every arm, ``repeats`` times, and summarise

[POS]
Three measures only: whether the task passed, what the run cost with the cache taken into account, and how long it took.
Arms are interleaved and their order rotates with the repeat, so a slow hour or a warm cache does not land on one arm.
The Wilson interval describes one arm's pooled rate; a difference between arms is judged on the paired difference of
per-task means, so the runs of one task never count as independent evidence. Runs are sequential because the arm switch
is process-wide, and an executor error aborts the run: a paid benchmark must not turn infrastructure failures into task failures.
"""

from __future__ import annotations

import statistics
import time
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from tests.performance.ptc_bench.arms import Arm, routing_arm
from tests.performance.ptc_bench.e2e_types import AgentExecutor, BenchTask, Pricing, RunRecord
from tests.performance.ptc_bench.stats import (
    Comparison,
    Interval,
    PairedDifference,
    check_comparisons,
    paired_difference,
    wilson_interval,
)


@dataclass(frozen=True, slots=True)
class ArmSummary:
    arm: str
    runs: int
    successes: int
    success_rate: Interval  # Wilson, descriptive
    total_cost: float
    total_seconds: float


@dataclass(frozen=True, slots=True)
class ComparisonResult:
    candidate: str
    baseline: str
    confirmatory: bool
    success: PairedDifference  # task success rate, candidate minus baseline
    cost: PairedDifference
    seconds: PairedDifference


@dataclass(frozen=True, slots=True)
class E2EReport:
    tasks: int
    repeats: int
    arms: tuple[ArmSummary, ...]
    comparisons: tuple[ComparisonResult, ...]
    records: tuple[RunRecord, ...]


def _arm_order(arms: Sequence[Arm], repeat: int) -> list[Arm]:
    shift = repeat % len(arms)
    return [*arms[shift:], *arms[:shift]]


def _per_task_means(records: Sequence[RunRecord], arm: str, value: Callable[[RunRecord], float]) -> dict[str, float]:
    grouped: dict[str, list[float]] = defaultdict(list)
    for record in records:
        if record.arm == arm:
            grouped[record.task_id].append(value(record))
    return {task_id: statistics.fmean(values) for task_id, values in grouped.items()}


def _difference(
    records: Sequence[RunRecord], comparison: Comparison, value: Callable[[RunRecord], float], tasks: Sequence[str]
) -> PairedDifference:
    baseline = _per_task_means(records, comparison.baseline, value)
    candidate = _per_task_means(records, comparison.candidate, value)
    return paired_difference([baseline[t] for t in tasks], [candidate[t] for t in tasks])


def _summarise(records: Sequence[RunRecord], arm: Arm) -> ArmSummary:
    own = [record for record in records if record.arm == arm]
    successes = sum(record.passed for record in own)
    return ArmSummary(
        arm=arm.value,
        runs=len(own),
        successes=successes,
        success_rate=wilson_interval(successes, len(own)),
        total_cost=sum(record.cost for record in own),
        total_seconds=sum(record.seconds for record in own),
    )


async def run_e2e(
    tasks: Sequence[BenchTask],
    arms: Sequence[Arm],
    executor: AgentExecutor,
    *,
    pricing: Pricing,
    repeats: int,
    comparisons: Sequence[Comparison],
    on_run: Callable[[RunRecord], None] | None = None,
) -> E2EReport:
    """Run every task under every arm ``repeats`` times. The comparison design is checked before anything is spent."""
    if repeats < 1 or not tasks:
        raise ValueError("a benchmark needs at least one task and one repeat")
    check_comparisons(comparisons)
    known = {arm.value for arm in arms}
    for comparison in comparisons:
        if not {comparison.candidate, comparison.baseline} <= known:
            raise ValueError(
                f"comparison {comparison.candidate!r} vs {comparison.baseline!r} names an arm that is not run"
            )
    records: list[RunRecord] = []
    for repeat in range(repeats):
        for task in tasks:
            for arm in _arm_order(arms, repeat):
                started = time.perf_counter()
                with routing_arm(arm):
                    outcome = await executor(task, arm)
                record = RunRecord(
                    task_id=task.task_id,
                    arm=arm.value,
                    repeat=repeat,
                    passed=outcome.passed,
                    cost=pricing.cost(outcome.usage),
                    seconds=time.perf_counter() - started,
                    usage=outcome.usage,
                )
                records.append(record)
                if on_run is not None:
                    on_run(record)
    task_ids = [task.task_id for task in tasks]
    return E2EReport(
        tasks=len(tasks),
        repeats=repeats,
        arms=tuple(_summarise(records, arm) for arm in arms),
        comparisons=tuple(_compare(records, comparison, task_ids) for comparison in comparisons),
        records=tuple(records),
    )


def _compare(records: Sequence[RunRecord], comparison: Comparison, tasks: Sequence[str]) -> ComparisonResult:
    return ComparisonResult(
        candidate=comparison.candidate,
        baseline=comparison.baseline,
        confirmatory=comparison.confirmatory,
        success=_difference(records, comparison, lambda record: float(record.passed), tasks),
        cost=_difference(records, comparison, lambda record: record.cost, tasks),
        seconds=_difference(records, comparison, lambda record: record.seconds, tasks),
    )
