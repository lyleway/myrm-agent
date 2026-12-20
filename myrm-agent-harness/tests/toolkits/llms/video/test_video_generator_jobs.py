"""The generator gives each config one provider run and names the upstream job a failed run left behind.

[POS]
Failover scenarios through ``VideoGenerator`` with scripted providers: no provider is run twice for one request, a
fallback never takes over silently from a job that may still bill, and a failure says which job it left running.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import httpx
import pytest

from myrm_agent_harness.toolkits.llms.video.generator import VideoGenerator
from myrm_agent_harness.toolkits.llms.video.models import (
    JobStatus,
    ModerationBlockedError,
    ProviderJob,
    VideoAsset,
    VideoGenerationConfig,
    VideoGenerationError,
)
from myrm_agent_harness.toolkits.llms.video.providers.base import ProviderOutput
from tests.toolkits.llms.video.runner_support import never as _never
from tests.toolkits.llms.video.scripted_provider import ScriptedProvider, status_error

_STILL_RUNNING = "was accepted and may still finish and be billed"


def _generator(
    providers: dict[str, ScriptedProvider],
    *,
    primary_deadline: float | None = None,
    max_retries: int = 1,
) -> VideoGenerator:
    """The first provider is the primary; the rest are its fallbacks in order."""
    names = list(providers)
    primary = VideoGenerationConfig(provider=names[0], model="m", max_retries=max_retries)
    if primary_deadline is not None:
        primary = primary.model_copy(update={"timeout_seconds": primary_deadline, "poll_interval_seconds": 0.005})
    config = primary.model_copy(
        update={"fallback_configs": [VideoGenerationConfig(provider=name, model="m") for name in names[1:]]}
    )
    registry = MagicMock()
    registry.get.side_effect = providers.get
    return VideoGenerator(config, registry)


async def test_a_success_reports_the_job_that_produced_the_video() -> None:
    providers = {"primary": ScriptedProvider(provider_id="primary", submits=[ProviderJob("job-42")])}

    result = await _generator(providers).generate("p")

    assert result.job_id == "job-42"
    assert result.to_dict()["job_id"] == "job-42"
    assert result.attempts == []


@pytest.mark.parametrize(
    "failure",
    [httpx.ReadTimeout("no answer"), status_error(502, "POST"), RuntimeError("unrecognized answer")],
    ids=["read-timeout", "http-502", "unknown"],
)
async def test_a_provider_is_never_run_twice_for_one_request(failure: Exception) -> None:
    primary = ScriptedProvider(provider_id="primary", submits=[failure])
    generator = _generator({"primary": primary}, max_retries=3)

    with pytest.raises(VideoGenerationError) as raised:
        await generator.generate("p")

    assert len(primary.submit_calls) == 1
    assert "may have accepted the request although no job id came back" in str(raised.value)


async def test_a_deadline_that_cuts_the_submission_off_warns_against_resubmitting() -> None:
    async def _never_answers(_request: object) -> ProviderJob:
        await _never()
        raise AssertionError("unreachable")

    primary = ScriptedProvider(provider_id="primary", submits=[_never_answers])
    generator = _generator({"primary": primary}, primary_deadline=0.2, max_retries=3)

    with pytest.raises(VideoGenerationError) as raised:
        await generator.generate("p")

    assert len(primary.submit_calls) == 1
    assert "no result within 0.2s" in str(raised.value)
    assert "may have accepted the request although no job id came back" in str(raised.value)


async def test_a_status_failure_does_not_submit_a_second_job() -> None:
    primary = ScriptedProvider(provider_id="primary", polls=[status_error(404)])
    generator = _generator({"primary": primary}, max_retries=3)

    with pytest.raises(VideoGenerationError, match="job-1"):
        await generator.generate("p")

    assert len(primary.submit_calls) == 1


async def test_a_deadline_hands_over_to_the_fallback_but_names_the_job_still_running() -> None:
    primary = ScriptedProvider(provider_id="primary", polls=[JobStatus.running()])
    fallback = ScriptedProvider(provider_id="fallback", submits=[ProviderJob("fb-7")])
    generator = _generator({"primary": primary, "fallback": fallback}, primary_deadline=0.2)

    result = await generator.generate("p")

    assert result.provider == "fallback"
    assert result.job_id == "fb-7"
    (attempt,) = result.attempts
    assert attempt.provider == "primary"
    assert attempt.job_id == "job-1"
    assert "Provider job job-1 " + _STILL_RUNNING in attempt.error
    assert "no result within 0.2s" in attempt.error
    assert result.to_dict()["failover_attempts"] == [
        {"provider": "primary", "model": "m", "error": attempt.error, "job_id": "job-1"}
    ]
    assert len(primary.submit_calls) == 1


async def test_a_job_that_failed_upstream_leaves_nothing_to_report() -> None:
    primary = ScriptedProvider(provider_id="primary", polls=[JobStatus.failed("render farm is full")])
    fallback = ScriptedProvider(provider_id="fallback")
    generator = _generator({"primary": primary, "fallback": fallback})

    result = await generator.generate("p")

    (attempt,) = result.attempts
    assert attempt.job_id is None
    assert "render farm is full" in attempt.error
    assert "billed" not in attempt.error
    assert "job_id" not in result.to_dict()["failover_attempts"][0]


async def test_when_every_provider_fails_the_summary_names_each_job() -> None:
    primary = ScriptedProvider(provider_id="primary", submits=[ProviderJob("p-1")], polls=[JobStatus.running()])
    fallback = ScriptedProvider(provider_id="fallback", submits=[ProviderJob("f-2")], polls=[status_error(404)])
    generator = _generator({"primary": primary, "fallback": fallback}, primary_deadline=0.2)

    with pytest.raises(VideoGenerationError) as raised:
        await generator.generate("p")

    message = str(raised.value)
    assert message.startswith("All 2 provider(s) failed.")
    assert "Provider job p-1 " + _STILL_RUNNING in message
    assert "Provider job f-2 " + _STILL_RUNNING in message
    assert generator.error_count == 1


async def test_a_video_the_provider_returned_but_is_not_a_video_names_the_job() -> None:
    not_a_video = ProviderOutput(
        assets=[VideoAsset(data=b"<html>nope</html>", mime_type="video/mp4", filename="v.mp4")]
    )
    primary = ScriptedProvider(provider_id="primary", retrieves=[not_a_video])
    generator = _generator({"primary": primary}, max_retries=3)

    with pytest.raises(VideoGenerationError, match="Invalid video content") as raised:
        await generator.generate("p")

    assert "Provider job job-1 finished upstream but no usable video came back from it" in str(raised.value)
    assert len(primary.submit_calls) == 1


async def test_a_moderation_refusal_from_the_job_stops_the_failover() -> None:
    primary = ScriptedProvider(provider_id="primary", polls=[JobStatus.failed("blocked by content_filter")])
    fallback = ScriptedProvider(provider_id="fallback")
    generator = _generator({"primary": primary, "fallback": fallback})

    with pytest.raises(ModerationBlockedError):
        await generator.generate("p")

    assert fallback.submit_calls == []
    assert generator.error_count == 1


async def test_a_long_provider_message_cannot_push_the_job_note_out_of_the_attempt() -> None:
    primary = ScriptedProvider(provider_id="primary", polls=[RuntimeError("x" * 5000)], submits=[ProviderJob("job-9")])
    generator = _generator({"primary": primary, "fallback": ScriptedProvider(provider_id="fallback")})

    result = await generator.generate("p")

    (attempt,) = result.attempts
    assert "[truncated]" in attempt.error
    assert attempt.error.endswith("do not resubmit it right away.")
    assert attempt.job_id == "job-9"
