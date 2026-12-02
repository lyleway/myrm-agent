"""The records of the end-to-end benchmark: tasks, token usage, prices and the executor contract.

[INPUT]
- .arms::Arm (POS: the routing arm a run is made under)

[OUTPUT]
- BenchTask, Usage, TaskRun, RunRecord: what goes into a run and what comes out of it
- Pricing: per-million-token prices that turn a usage into a cache-weighted cost
- AgentExecutor: the callable a person supplies to run one task with a real agent

[POS]
The seam between this benchmark and a real agent. The harness cannot know a task's right answer, the model to bill or
the provider's usage fields, so the executor returns only a verdict and a normalised usage; the runner measures time itself
and prices the usage with prices the caller states, because prices change and a stale default would silently mislead.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from tests.performance.ptc_bench.arms import Arm

_PER_MILLION = 1_000_000


@dataclass(frozen=True, slots=True)
class BenchTask:
    task_id: str
    prompt: str
    expected: str = ""  # whatever the executor needs to judge the outcome; the runner never reads it


@dataclass(frozen=True, slots=True)
class Usage:
    """Provider-reported tokens of one run, summed over its model calls.

    ``prompt_tokens`` counts every prompt token including the cached ones and the cache writes, as OpenAI-style usage does;
    an executor over a provider that reports them apart adds them up first.
    """

    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int = 0  # prompt tokens served from the cache
    cache_write_tokens: int = 0  # prompt tokens written to the cache

    def __post_init__(self) -> None:
        if min(self.prompt_tokens, self.completion_tokens, self.cached_tokens, self.cache_write_tokens) < 0:
            raise ValueError("token counts cannot be negative")
        if self.cached_tokens + self.cache_write_tokens > self.prompt_tokens:
            raise ValueError("cached and cache-write tokens are part of the prompt tokens")


@dataclass(frozen=True, slots=True)
class Pricing:
    """Prices per million tokens as the provider bills them. There is no default: prices change."""

    input: float
    cached_input: float
    output: float
    cache_write: float | None = None  # None: cache writes bill as plain input

    def cost(self, usage: Usage) -> float:
        write_price = self.input if self.cache_write is None else self.cache_write
        fresh = usage.prompt_tokens - usage.cached_tokens - usage.cache_write_tokens
        billed = (
            fresh * self.input
            + usage.cached_tokens * self.cached_input
            + usage.cache_write_tokens * write_price
            + usage.completion_tokens * self.output
        )
        return billed / _PER_MILLION


@dataclass(frozen=True, slots=True)
class TaskRun:
    passed: bool
    usage: Usage


@dataclass(frozen=True, slots=True)
class RunRecord:
    task_id: str
    arm: str
    repeat: int
    passed: bool
    cost: float
    seconds: float
    usage: Usage


class AgentExecutor(Protocol):
    """Runs one task with a real agent and judges it. The agent must be built inside the call, where the arm applies."""

    async def __call__(self, task: BenchTask, arm: Arm) -> TaskRun: ...
