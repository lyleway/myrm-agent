"""The run deadline a provider is given and the chain of configs a request tries.

[POS]
A provider that declares a minimum run deadline is waited on at least that long however short the config's deadline is;
a provider without one keeps the config's. Scenarios run through ``VideoGenerationProvider.generate`` against a scripted
provider, so they cover the template and the runner exactly as the engine uses them.
"""

from __future__ import annotations

from typing import ClassVar

import pytest

from myrm_agent_harness.toolkits.llms.video.models import JobState, JobStatus, JobTrace, VideoGenerationConfig
from tests.toolkits.llms.video.runner_support import REAL_SLEEP
from tests.toolkits.llms.video.runner_support import config as _config
from tests.toolkits.llms.video.runner_support import fast_deadline as _fast_deadline
from tests.toolkits.llms.video.scripted_provider import ScriptedProvider


class _OneCallProvider(ScriptedProvider):
    """A provider whose single call needs time, so it declares a minimum run deadline."""

    MIN_RUN_DEADLINE_SECONDS: ClassVar[int] = 2


async def _finishes_after_a_while() -> JobStatus:
    await REAL_SLEEP(0.3)
    return JobStatus.succeeded({})


# --- the deadline a provider is given --------------------------------------------------------------------------------


def test_without_a_minimum_the_run_deadline_is_the_configs() -> None:
    assert ScriptedProvider().run_deadline_seconds(_config(timeout_seconds=120)) == 120.0


def test_a_minimum_lifts_a_shorter_config_and_a_longer_config_still_wins() -> None:
    provider = _OneCallProvider()

    assert provider.run_deadline_seconds(_config(timeout_seconds=1)) == 2.0
    assert provider.run_deadline_seconds(_config(timeout_seconds=30)) == 30.0


async def test_the_runner_waits_out_the_minimum_when_the_config_asks_for_less() -> None:
    provider = _OneCallProvider(polls=[_finishes_after_a_while])
    trace = JobTrace()

    output = await provider.generate("p", _fast_deadline(_config(), 0.05), trace=trace)

    assert len(output.assets) == 1
    assert trace.state is JobState.SUCCEEDED
    assert provider.poll_calls == 1


async def test_a_provider_without_a_minimum_is_cut_off_at_the_configs_deadline() -> None:
    provider = ScriptedProvider(polls=[_finishes_after_a_while])
    trace = JobTrace()

    with pytest.raises(TimeoutError):
        await provider.generate("p", _fast_deadline(_config(), 0.05), trace=trace)

    assert trace.job_id == "job-1"
    assert trace.state is not JobState.SUCCEEDED


# --- the chain of configs a request tries ----------------------------------------------------------------------------


def _chain_config() -> VideoGenerationConfig:
    fallback = VideoGenerationConfig(provider="qwen", model="wan")
    return VideoGenerationConfig(provider="gemini", model="omni", fallback_configs=[fallback])


def test_without_an_override_the_primary_comes_first_and_the_fallbacks_follow() -> None:
    config = _chain_config()

    assert [(cfg.provider, cfg.model) for cfg in config.run_chain()] == [("gemini", "omni"), ("qwen", "wan")]


@pytest.mark.parametrize(
    ("provider_id", "model", "first"),
    [("fal", None, ("fal", "omni")), (None, "other", ("gemini", "other")), ("fal", "kling", ("fal", "kling"))],
)
def test_an_explicit_provider_or_model_replaces_the_primary_and_the_fallbacks_still_follow(
    provider_id: str | None, model: str | None, first: tuple[str, str]
) -> None:
    config = _chain_config()

    chain = config.run_chain(provider_id, model)

    assert [(cfg.provider, cfg.model) for cfg in chain] == [first, ("qwen", "wan")]
    assert (config.provider, config.model) == ("gemini", "omni")
