"""Helpers of the job runner tests.

[POS]
Builders and drivers the runner test modules share: a config, a deadline short enough to test, and a run that is
aborted once a condition holds.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest

from myrm_agent_harness.toolkits.llms.video.models import JobTrace, VideoGenerationConfig
from tests.toolkits.llms.video.scripted_provider import ScriptedProvider

REAL_SLEEP = asyncio.sleep


def config(**overrides: object) -> VideoGenerationConfig:
    return VideoGenerationConfig(provider="scripted", model="m", **overrides)  # type: ignore[arg-type]


def fast_deadline(config: VideoGenerationConfig, seconds: float = 0.2) -> VideoGenerationConfig:
    """``timeout_seconds`` is an int field; a copy skips validation so a deadline test need not wait whole seconds."""
    return config.model_copy(update={"timeout_seconds": seconds, "poll_interval_seconds": 0.005})


async def never() -> None:
    await REAL_SLEEP(3600)


async def run_until(
    provider: ScriptedProvider,
    config: VideoGenerationConfig,
    trace: JobTrace,
    *,
    ready: Callable[[], bool],
) -> None:
    """Start a run, abort it once ``ready`` holds, and wait for the abort to finish."""
    task = asyncio.create_task(provider.generate("p", config, trace=trace))
    while not ready():
        await REAL_SLEEP(0.005)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
