"""Statistics of the PTC benchmark: a Wilson interval for a rate, a task-level paired difference for a comparison.

[INPUT]
- (none)

[OUTPUT]
- Interval, PairedDifference: the figures a report prints
- wilson_interval(): the interval of a success rate over independent runs
- quantile(): an observed value at a share of an ascending sequence
- paired_difference(): the mean difference of two arms over the tasks both ran, with a bootstrap interval that resamples
  whole tasks
- Comparison, check_comparisons(): the pairs a report compares and the cap on the confirmatory ones

[POS]
Everything a benchmark verdict rests on, pure and seeded. Repeats of one task are not independent runs, so a comparison
resamples tasks (each reduced to its mean over repeats) and never single runs; the Wilson interval of a pooled rate is
a description of one arm, not evidence for a difference. No effect size is hard-coded: a difference is read from its
interval, and only two comparisons may be confirmatory, the rest are exploratory and say so.
"""

from __future__ import annotations

import random
import statistics
from collections.abc import Sequence
from dataclasses import dataclass

MAX_CONFIRMATORY = 2
"""The confirmatory comparisons one report may carry; every further one raises the chance of a false finding."""

_CONFIDENCE = 0.95
_RESAMPLES = 4_000


@dataclass(frozen=True, slots=True)
class Interval:
    low: float
    high: float


@dataclass(frozen=True, slots=True)
class PairedDifference:
    """``candidate - baseline`` over the tasks both ran: its mean and the interval of that mean."""

    tasks: int
    mean: float
    interval: Interval

    @property
    def excludes_zero(self) -> bool:
        return self.interval.low > 0 or self.interval.high < 0


@dataclass(frozen=True, slots=True)
class Comparison:
    """One pair a report compares; ``confirmatory`` ones are the claims the benchmark was designed to test."""

    candidate: str
    baseline: str
    confirmatory: bool = False


def check_comparisons(comparisons: Sequence[Comparison]) -> None:
    """Refuse a design that tests more than ``MAX_CONFIRMATORY`` claims or compares an arm with itself."""
    if sum(c.confirmatory for c in comparisons) > MAX_CONFIRMATORY:
        raise ValueError(f"at most {MAX_CONFIRMATORY} comparisons may be confirmatory")
    for comparison in comparisons:
        if comparison.candidate == comparison.baseline:
            raise ValueError(f"comparison of {comparison.candidate!r} with itself")


def quantile(ascending: Sequence[float], share: float) -> float:
    """The value at *share* of an ascending sequence: nearest rank, so it is always one that was observed."""
    return ascending[min(int(share * len(ascending)), len(ascending) - 1)]


def wilson_interval(successes: int, runs: int, *, confidence: float = _CONFIDENCE) -> Interval:
    """The Wilson score interval of ``successes`` in ``runs`` independent trials."""
    if runs <= 0:
        raise ValueError("a rate needs at least one run")
    if not 0 <= successes <= runs:
        raise ValueError(f"successes {successes} outside 0..{runs}")
    z = statistics.NormalDist().inv_cdf((1 + confidence) / 2)
    p = successes / runs
    denominator = 1 + z * z / runs
    centre = (p + z * z / (2 * runs)) / denominator
    margin = z * ((p * (1 - p) / runs + z * z / (4 * runs * runs)) ** 0.5) / denominator
    return Interval(max(0.0, centre - margin), min(1.0, centre + margin))


def paired_difference(
    baseline: Sequence[float],
    candidate: Sequence[float],
    *,
    seed: int = 0,
    confidence: float = _CONFIDENCE,
    resamples: int = _RESAMPLES,
) -> PairedDifference:
    """``candidate - baseline`` per task (the two sequences are aligned by task), with a percentile bootstrap interval."""
    if len(baseline) != len(candidate):
        raise ValueError("the two arms must cover the same tasks")
    if not baseline:
        raise ValueError("a comparison needs at least one task")
    differences = [c - b for b, c in zip(baseline, candidate, strict=True)]
    mean = statistics.fmean(differences)
    if len(set(differences)) == 1:
        return PairedDifference(len(differences), mean, Interval(mean, mean))
    rng = random.Random(seed)
    tasks = len(differences)
    means = sorted(statistics.fmean(rng.choices(differences, k=tasks)) for _ in range(resamples))
    tail = (1 - confidence) / 2
    low = means[int(tail * resamples)]
    high = means[min(int((1 - tail) * resamples), resamples - 1)]
    return PairedDifference(tasks, mean, Interval(low, high))
