"""The job runner's submission policy: only a request the provider never took is sent again, with its original key.

[POS]
Scenarios run through ``VideoGenerationProvider.generate`` against a scripted provider, so they cover the template and
the runner exactly as the engine uses them.
"""

from __future__ import annotations

import httpx
import pytest

from myrm_agent_harness.toolkits.llms._media_shared.upstream_failures import SubmitOutcome
from myrm_agent_harness.toolkits.llms.video.models import (
    JobTrace,
    ProviderJob,
)
from tests.toolkits.llms.video.runner_support import config as _config
from tests.toolkits.llms.video.scripted_provider import ScriptedProvider, status_error

# --- the submission is the only step sent again -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "refusal",
    [httpx.ConnectError("refused"), httpx.ConnectTimeout("no connection"), status_error(429, "POST")],
    ids=["connect-error", "connect-timeout", "rate-limited"],
)
async def test_a_submission_the_provider_never_took_is_sent_again_once_with_the_same_key(
    refusal: Exception, sleeps: list[float]
) -> None:
    provider = ScriptedProvider(submits=[refusal, ProviderJob("job-1")])

    await provider.generate("p", _config())

    assert len(provider.submit_calls) == 2
    assert provider.submit_calls[0].idempotency_key == provider.submit_calls[1].idempotency_key
    assert sleeps == [2.0]


async def test_resends_wait_a_growing_step_and_stop_at_max_retries(sleeps: list[float]) -> None:
    provider = ScriptedProvider(
        submits=[httpx.ConnectError("1"), httpx.ConnectError("2"), httpx.ConnectError("3"), ProviderJob("job-1")]
    )

    await provider.generate("p", _config(max_retries=3))

    assert len(provider.submit_calls) == 4
    assert sleeps == [2.0, 4.0, 6.0]


async def test_a_submission_refused_more_often_than_max_retries_raises_the_last_failure(sleeps: list[float]) -> None:
    provider = ScriptedProvider(submits=[httpx.ConnectError("1"), httpx.ConnectError("2")])
    trace = JobTrace()

    with pytest.raises(httpx.ConnectError, match="2"):
        await provider.generate("p", _config(max_retries=1), trace=trace)

    assert len(provider.submit_calls) == 2
    assert trace.submit_outcome is SubmitOutcome.NOT_ACCEPTED


async def test_max_retries_zero_never_sends_a_submission_again(sleeps: list[float]) -> None:
    provider = ScriptedProvider(submits=[httpx.ConnectError("refused")])

    with pytest.raises(httpx.ConnectError):
        await provider.generate("p", _config(max_retries=0))

    assert len(provider.submit_calls) == 1
    assert sleeps == []


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ReadTimeout("no answer"),
        httpx.RemoteProtocolError("closed without an answer"),
        status_error(500, "POST"),
        status_error(502, "POST"),
        status_error(504, "POST"),
        RuntimeError("unrecognized answer"),
    ],
    ids=["read-timeout", "dropped", "http-500", "http-502", "http-504", "unknown"],
)
async def test_a_submission_the_provider_may_have_taken_is_never_sent_again(
    failure: Exception, sleeps: list[float]
) -> None:
    provider = ScriptedProvider(submits=[failure])
    trace = JobTrace()

    with pytest.raises(type(failure)):
        await provider.generate("p", _config(max_retries=3), trace=trace)

    assert len(provider.submit_calls) == 1
    assert trace.submit_outcome is SubmitOutcome.UNCERTAIN
    assert trace.job is None
    assert sleeps == []


@pytest.mark.parametrize("status", [400, 401, 402, 403, 422])
async def test_a_submission_the_provider_refused_is_never_sent_again(status: int, sleeps: list[float]) -> None:
    provider = ScriptedProvider(submits=[status_error(status, "POST")])
    trace = JobTrace()

    with pytest.raises(httpx.HTTPStatusError):
        await provider.generate("p", _config(max_retries=3), trace=trace)

    assert len(provider.submit_calls) == 1
    assert trace.submit_outcome is SubmitOutcome.REJECTED


async def test_an_accepted_submission_clears_the_failure_of_an_earlier_attempt(sleeps: list[float]) -> None:
    provider = ScriptedProvider(submits=[httpx.ConnectError("refused"), ProviderJob("job-1")])
    trace = JobTrace()

    await provider.generate("p", _config(), trace=trace)

    assert trace.submit_outcome is None
    assert trace.job == ProviderJob("job-1")


async def test_each_logical_request_mints_its_own_idempotency_key() -> None:
    provider = ScriptedProvider(submits=[ProviderJob("a"), ProviderJob("b")])

    await provider.generate("p", _config())
    await provider.generate("p", _config())

    first, second = (request.idempotency_key for request in provider.submit_calls)
    assert first != second
    assert len(first) == 36


async def test_the_provider_hears_about_the_job_through_the_progress_callback() -> None:
    messages: list[str] = []

    async def _progress(message: str) -> None:
        messages.append(message)

    provider = ScriptedProvider()
    await provider.generate("p", _config(progress_callback=_progress))

    assert messages == ["Generation complete, downloading video..."]
