"""The end-to-end runner on a scripted agent: design checks, arm rotation, the arm in force, cost and statistics."""

from __future__ import annotations

import sys

import pytest

from myrm_agent_harness.agent._factory import external_tools
from tests.performance.ptc_bench.arms import Arm
from tests.performance.ptc_bench.e2e import E2EReport, run_e2e
from tests.performance.ptc_bench.e2e_types import BenchTask, Pricing, RunRecord, TaskRun, Usage
from tests.performance.ptc_bench.scripted_agent import RUN_SECONDS, ScriptedAgent
from tests.performance.ptc_bench.stats import Comparison

PRICING = Pricing(input=2.0, cached_input=0.5, output=8.0)
ALL_ARMS = [Arm.OFF, Arm.AUTO, Arm.ONLY]
TASKS = [BenchTask(f"t{index}", f"prompt {index}") for index in range(6)]


DESIGN = [Comparison("only", "off", confirmatory=True), Comparison("auto", "off")]


async def _run(
    agent: ScriptedAgent, *, comparisons: list[Comparison] | None = None, repeats: int = 2
) -> tuple[E2EReport, list[RunRecord]]:
    records: list[RunRecord] = []
    report = await run_e2e(
        TASKS,
        ALL_ARMS,
        agent,
        pricing=PRICING,
        repeats=repeats,
        comparisons=DESIGN if comparisons is None else comparisons,
        on_run=records.append,
    )
    return report, records


class TestPricing:
    def test_cache_weighted_cost(self) -> None:
        pricing = Pricing(input=3.0, cached_input=0.3, output=15.0, cache_write=3.75)
        usage = Usage(prompt_tokens=1_000, completion_tokens=50, cached_tokens=400, cache_write_tokens=100)
        assert pricing.cost(usage) == pytest.approx((500 * 3.0 + 400 * 0.3 + 100 * 3.75 + 50 * 15.0) / 1e6)

    def test_cache_writes_bill_as_input_when_no_write_price_is_given(self) -> None:
        usage = Usage(prompt_tokens=1_000, completion_tokens=0, cache_write_tokens=200)
        assert Pricing(input=2.0, cached_input=0.5, output=8.0).cost(usage) == pytest.approx(1_000 * 2.0 / 1e6)

    @pytest.mark.parametrize(
        "fields",
        [
            {"prompt_tokens": -1, "completion_tokens": 0},
            {"prompt_tokens": 10, "completion_tokens": 0, "cached_tokens": 8, "cache_write_tokens": 3},
        ],
    )
    def test_an_impossible_usage_is_refused(self, fields: dict[str, int]) -> None:
        with pytest.raises(ValueError):
            Usage(**fields)


class TestDesign:
    async def test_a_third_confirmatory_comparison_is_refused_before_anything_is_spent(self) -> None:
        agent = ScriptedAgent()
        design = [Comparison("auto", "off", True), Comparison("only", "off", True), Comparison("only", "auto", True)]
        with pytest.raises(ValueError, match="confirmatory"):
            await _run(agent, comparisons=design)
        assert agent.calls == []

    async def test_a_comparison_naming_an_arm_that_is_not_run_is_refused_before_anything_is_spent(self) -> None:
        agent = ScriptedAgent()
        with pytest.raises(ValueError, match="not run"):
            await run_e2e(
                TASKS, [Arm.OFF, Arm.AUTO], agent, pricing=PRICING, repeats=1, comparisons=[Comparison("only", "off")]
            )
        assert agent.calls == []

    @pytest.mark.parametrize(("tasks", "repeats"), [([], 1), (TASKS, 0)])
    async def test_nothing_to_run_is_refused(self, tasks: list[BenchTask], repeats: int) -> None:
        with pytest.raises(ValueError):
            await run_e2e(tasks, ALL_ARMS, ScriptedAgent(), pricing=PRICING, repeats=repeats, comparisons=[])

    async def test_an_executor_error_aborts_the_run_and_keeps_what_was_already_paid_for(self) -> None:
        records: list[RunRecord] = []

        async def failing(task: BenchTask, arm: Arm) -> TaskRun:
            if len(records) == 4:
                raise ConnectionError("provider unreachable")
            return TaskRun(True, Usage(prompt_tokens=10, completion_tokens=1))

        with pytest.raises(ConnectionError):
            await run_e2e(TASKS, ALL_ARMS, failing, pricing=PRICING, repeats=1, comparisons=[], on_run=records.append)
        assert len(records) == 4


class TestExecution:
    async def test_every_task_runs_under_every_arm_for_every_repeat(self) -> None:
        agent = ScriptedAgent()
        report, records = await _run(agent)
        assert len(records) == len(TASKS) * len(ALL_ARMS) * 2
        assert len(report.records) == len(records)
        assert {(r.task_id, r.arm, r.repeat) for r in records} == {
            (task.task_id, arm.value, repeat) for task in TASKS for arm in ALL_ARMS for repeat in range(2)
        }

    async def test_arms_rotate_with_the_repeat(self) -> None:
        _, records = await _run(ScriptedAgent())
        first_arm = {repeat: next(r.arm for r in records if r.repeat == repeat) for repeat in (0, 1)}
        assert first_arm == {0: "off", 1: "auto"}

    async def test_the_arm_is_in_force_while_the_agent_runs_and_gone_afterwards(self) -> None:
        agent = ScriptedAgent()
        production = external_tools.direct_budget(None, scripts_available=True)
        await _run(agent)
        seen = {arm: {pool for _, a, pool in agent.calls if a == arm} for arm in ("off", "auto", "only")}
        assert seen == {"off": {sys.maxsize}, "auto": {production}, "only": {0}}
        assert production == external_tools.direct_budget(None, scripts_available=True)


class TestReport:
    async def test_per_arm_totals_and_wilson_intervals(self) -> None:
        report, _ = await _run(ScriptedAgent())
        by_arm = {summary.arm: summary for summary in report.arms}
        assert by_arm["off"].successes == by_arm["off"].runs == 12
        assert by_arm["only"].successes == 8  # tasks 0 and 3 fail, twice
        for summary in by_arm.values():
            assert summary.success_rate.low <= summary.successes / summary.runs <= summary.success_rate.high
        assert by_arm["off"].total_cost == pytest.approx(12 * PRICING.cost(Usage(10_000, 100, 6_000)))

    async def test_paired_differences_are_taken_over_tasks_and_signed_candidate_minus_baseline(self) -> None:
        report, _ = await _run(ScriptedAgent())
        only = next(c for c in report.comparisons if c.candidate == "only")
        assert only.confirmatory
        assert only.success.tasks == len(TASKS)
        assert only.success.mean == pytest.approx(-2 / 6)  # two of six tasks fail under only
        saved = PRICING.cost(Usage(10_000, 100, 6_000)) - PRICING.cost(Usage(4_000, 100, 2_000))
        assert only.cost.mean == pytest.approx(-saved)
        assert only.cost.excludes_zero
        auto = next(c for c in report.comparisons if c.candidate == "auto")
        assert not auto.confirmatory
        assert auto.success.mean == pytest.approx(0.0)

    async def test_the_time_of_a_run_is_measured_by_the_runner(self) -> None:
        report, records = await _run(ScriptedAgent())
        assert all(record.seconds >= RUN_SECONDS for record in records)
        assert sum(r.seconds for r in records) == pytest.approx(sum(s.total_seconds for s in report.arms))
