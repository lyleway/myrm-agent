"""A scripted stand-in for a real agent, to exercise the end-to-end runner without a model.

[INPUT]
- .arms::Arm (POS: the routing arm a run is made under)
- .e2e_types::BenchTask, TaskRun, Usage (POS: the executor contract)
- agent._factory.external_tools::direct_budget (POS: the direct pool the arm switch rewrites, read here to show the arm is in force)

[OUTPUT]
- ScriptedAgent: an ``AgentExecutor`` whose verdict and usage depend only on the task id and the arm, and that takes ``RUN_SECONDS`` per run

[POS]
The test double of the executor seam. ``off`` passes every task with the largest prompt, ``auto`` with a middle one, and
``only`` fails every third task with the smallest prompt, so a runner that mixes up arms, tasks or signs is caught by figures
a person can verify by hand. It records the direct pool in force at each call, which proves the arm switch is active
while the agent runs.
"""

from __future__ import annotations

import asyncio

from myrm_agent_harness.agent._factory import external_tools
from tests.performance.ptc_bench.arms import Arm
from tests.performance.ptc_bench.e2e_types import BenchTask, TaskRun, Usage

RUN_SECONDS = 0.002


class ScriptedAgent:
    """Calls are recorded as ``(task id, arm, direct pool in force)``."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, int]] = []

    async def __call__(self, task: BenchTask, arm: Arm) -> TaskRun:
        self.calls.append((task.task_id, arm.value, external_tools.direct_budget(None, scripts_available=True)))
        await asyncio.sleep(RUN_SECONDS)
        index = int(task.task_id.removeprefix("t"))
        if arm is Arm.OFF:
            return TaskRun(True, Usage(prompt_tokens=10_000, completion_tokens=100, cached_tokens=6_000))
        if arm is Arm.ONLY:
            return TaskRun(index % 3 != 0, Usage(prompt_tokens=4_000, completion_tokens=100, cached_tokens=2_000))
        return TaskRun(True, Usage(prompt_tokens=7_000, completion_tokens=100, cached_tokens=4_000))
