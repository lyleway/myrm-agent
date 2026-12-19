"""The job runner's reads: status polls and downloads repeat on the same job and never submit again.

[POS]
Scenarios run through ``VideoGenerationProvider.generate`` against a scripted provider, so they cover the template and
the runner exactly as the engine uses them.
"""

from __future__ import annotations

import httpx
import pytest

from myrm_agent_harness.toolkits.llms.video.models import (
    JobState,
    JobStatus,
    JobTrace,
)
from tests.toolkits.llms.video.runner_support import config as _config
from tests.toolkits.llms.video.scripted_provider import ScriptedProvider, mp4_output, status_error

# --- status reads and downloads repeat on the same job ---------------------------------------------------------------


async def test_a_status_read_that_fails_transiently_is_read_again_on_the_same_job(sleeps: list[float]) -> None:
    provider = ScriptedProvider(polls=[status_error(502), JobStatus.succeeded({})])
    trace = JobTrace()

    output = await provider.generate("p", _config(), trace=trace)

    assert len(output.assets) == 1
    assert len(provider.submit_calls) == 1
    assert provider.poll_calls == 2
    assert trace.job_id == "job-1"
    assert trace.state is JobState.SUCCEEDED
    assert sleeps == [3.0]


async def test_a_download_that_fails_transiently_is_downloaded_again_on_the_same_job(sleeps: list[float]) -> None:
    provider = ScriptedProvider(retrieves=[status_error(503), mp4_output()])

    output = await provider.generate("p", _config())

    assert len(output.assets) == 1
    assert len(provider.submit_calls) == 1
    assert provider.retrieve_calls == 2
    assert sleeps == [2.0]


@pytest.mark.parametrize(
    "failure", [httpx.ReadTimeout("slow"), httpx.RemoteProtocolError("dropped"), status_error(429)]
)
async def test_a_transport_failure_while_waiting_is_read_again(failure: Exception, sleeps: list[float]) -> None:
    provider = ScriptedProvider(polls=[failure, JobStatus.running(), JobStatus.succeeded({})])

    await provider.generate("p", _config())

    assert len(provider.submit_calls) == 1
    assert provider.poll_calls == 3


async def test_a_status_read_the_provider_refuses_fails_at_once(sleeps: list[float]) -> None:
    provider = ScriptedProvider(polls=[status_error(404)])
    trace = JobTrace()

    with pytest.raises(httpx.HTTPStatusError):
        await provider.generate("p", _config(), trace=trace)

    assert provider.poll_calls == 1
    assert len(provider.submit_calls) == 1
    assert trace.job_id == "job-1"
    assert sleeps == []


async def test_a_status_endpoint_that_keeps_failing_ends_the_run_with_the_job_named(sleeps: list[float]) -> None:
    provider = ScriptedProvider(polls=[status_error(502)])
    trace = JobTrace()

    with pytest.raises(httpx.HTTPStatusError):
        await provider.generate("p", _config(), trace=trace)

    assert provider.poll_calls == 5
    assert len(provider.submit_calls) == 1
    assert trace.job_id == "job-1"


async def test_a_successful_read_resets_the_count_of_consecutive_failures(sleeps: list[float]) -> None:
    flaky = [status_error(502)] * 4
    provider = ScriptedProvider(polls=[*flaky, JobStatus.running(), *flaky, JobStatus.succeeded({})])

    await provider.generate("p", _config())

    assert provider.poll_calls == 10
    assert len(provider.submit_calls) == 1


async def test_a_download_that_keeps_failing_ends_after_three_attempts(sleeps: list[float]) -> None:
    provider = ScriptedProvider(retrieves=[status_error(502)])

    with pytest.raises(httpx.HTTPStatusError):
        await provider.generate("p", _config())

    assert provider.retrieve_calls == 3
    assert len(provider.submit_calls) == 1


async def test_a_download_the_provider_refuses_fails_at_once(sleeps: list[float]) -> None:
    provider = ScriptedProvider(retrieves=[status_error(403)])

    with pytest.raises(httpx.HTTPStatusError):
        await provider.generate("p", _config())

    assert provider.retrieve_calls == 1


async def test_a_job_that_fails_upstream_raises_its_reason_without_a_cancel(sleeps: list[float]) -> None:
    provider = ScriptedProvider(
        polls=[JobStatus.running(), JobStatus.failed("render farm rejected the prompt")], cancel_supported=True
    )
    trace = JobTrace()

    with pytest.raises(RuntimeError, match="render farm rejected the prompt"):
        await provider.generate("p", _config(), trace=trace)

    assert trace.state is JobState.FAILED
    assert provider.cancel_calls == []
    assert len(provider.submit_calls) == 1


async def test_the_poll_budget_ends_the_wait_without_a_second_job(sleeps: list[float]) -> None:
    provider = ScriptedProvider(polls=[JobStatus.running()], cancel_supported=True)
    trace = JobTrace()

    with pytest.raises(TimeoutError, match="job-1 did not finish in time"):
        await provider.generate("p", _config(max_poll_attempts=3), trace=trace)

    assert provider.poll_calls == 3
    assert len(provider.submit_calls) == 1
    assert provider.cancel_calls == []
    assert trace.state is JobState.RUNNING


async def test_a_run_always_closes_its_client(sleeps: list[float]) -> None:
    provider = ScriptedProvider(polls=[status_error(404)])

    with pytest.raises(httpx.HTTPStatusError):
        await provider.generate("p", _config())

    assert [client.is_closed for client in provider.clients] == [True]
