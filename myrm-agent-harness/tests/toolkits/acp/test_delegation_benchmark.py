"""The delegation benchmark runs end to end and its self-tests pass, so the numbers published from it cannot rot.

The report is taken once with a handful of samples: the sizes are not what is checked, the shape is, and so is every
self-test verdict (each is pass or fail against what the layer promises, with only a hang as a timing condition).
"""

from __future__ import annotations

import importlib
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import cast

import pytest

_BENCHMARKS = Path(__file__).resolve().parents[3] / "benchmarks"
_METRICS = {"agent_floor", "cold_turn", "cold_turn_host_cpu", "warm_first_text", "warm_turn", "approval_round_trip"}
_SELF_TESTS = ["message_delivery", "loop_stall", "agent_killed", "network_cut", "host_restart"]


@pytest.fixture(scope="module")
def bench() -> Iterator[ModuleType]:
    """The benchmark module; it lives beside its scripted agent, outside the package, so its folder is put on the path."""
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(_BENCHMARKS))
        yield importlib.import_module("bench_delegation")


@pytest.fixture(scope="module")
def report(bench: ModuleType) -> dict[str, object]:
    return cast(dict[str, object], bench.run(rounds=2, warm_turns=3, approvals=3))


def _observed(report: dict[str, object]) -> dict[str, dict[str, object]]:
    """What each self-test saw, by name."""
    verdicts = cast(list[dict[str, object]], report["self_tests"])
    return {str(verdict["name"]): cast(dict[str, object], verdict["observed"]) for verdict in verdicts}


def test_every_metric_is_reported_with_its_sample_count(report: dict[str, object]) -> None:
    metrics = cast(dict[str, dict[str, float]], report["metrics"])

    assert set(metrics) == _METRICS
    assert {name: summary["n"] for name, summary in metrics.items()} == {
        "agent_floor": 2,
        "cold_turn": 2,
        "cold_turn_host_cpu": 2,
        "warm_first_text": 3,
        "warm_turn": 3,
        "approval_round_trip": 3,
    }
    for name, summary in metrics.items():
        # The process clock ticks about every 16 ms on Windows, so a cold turn cheaper than a tick costs it nothing.
        assert (0 if name == "cold_turn_host_cpu" else 1e-9) <= summary["min_ms"], name
        assert summary["min_ms"] <= summary["median_ms"] <= summary["p95_ms"] <= summary["max_ms"], name


def test_a_warm_turn_costs_less_than_starting_the_agent(report: dict[str, object]) -> None:
    metrics = cast(dict[str, dict[str, float]], report["metrics"])

    assert metrics["warm_turn"]["median_ms"] < metrics["cold_turn"]["median_ms"]
    assert metrics["warm_turn"]["median_ms"] < metrics["agent_floor"]["median_ms"]


def test_the_environment_the_numbers_were_taken_on_is_part_of_the_report(report: dict[str, object]) -> None:
    environment = cast(dict[str, object], report["environment"])

    assert {"harness", "python", "platform", "cpus", "load_average_start", "load_average_end"} <= set(environment)


def test_all_five_self_tests_ran_and_passed(report: dict[str, object]) -> None:
    verdicts = cast(list[dict[str, object]], report["self_tests"])

    assert [verdict["name"] for verdict in verdicts] == _SELF_TESTS
    assert {str(verdict["name"]): verdict["observed"] for verdict in verdicts if not verdict["passed"]} == {}


def test_a_killed_agent_ends_the_turn_as_a_retryable_crash_and_keeps_the_conversation(
    report: dict[str, object],
) -> None:
    killed = _observed(report)["agent_killed"]

    assert killed["error_code"] == "process_crashed"
    assert killed["retryable"] is True
    assert killed["history_kept"] is True


def test_no_follow_up_is_dropped_and_none_overtakes_another(report: dict[str, object]) -> None:
    assert _observed(report)["message_delivery"] == {"sent": 3, "dropped": 0, "in_order": True}
