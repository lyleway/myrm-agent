"""The job runner's endings: the local deadline leaves the job running, an abort cancels it upstream where it can.

[POS]
Scenarios run through ``VideoGenerationProvider.generate`` against a scripted provider, so they cover the template and
the runner exactly as the engine uses them.
"""

from __future__ import annotations

import asyncio
import logging

import httpx
import pytest

from myrm_agent_harness.toolkits.llms._media_shared.upstream_failures import SubmitOutcome
from myrm_agent_harness.toolkits.llms.video import job_runner
from myrm_agent_harness.toolkits.llms.video.models import (
    JobState,
    JobStatus,
    JobTrace,
    ProviderJob,
)
from myrm_agent_harness.toolkits.llms.video.providers.base import ProviderOutput
from tests.toolkits.llms.video.runner_support import config as _config
from tests.toolkits.llms.video.runner_support import fast_deadline as _fast_deadline
from tests.toolkits.llms.video.runner_support import never as _never
from tests.toolkits.llms.video.runner_support import run_until as _run_until
from tests.toolkits.llms.video.scripted_provider import ScriptedProvider

# --- the local deadline ----------------------------------------------------------------------------------------------


async def test_the_deadline_leaves_the_job_running_and_names_it_in_the_trace() -> None:
    provider = ScriptedProvider(polls=[JobStatus.running()], cancel_supported=True)
    trace = JobTrace()

    with pytest.raises(TimeoutError):
        await provider.generate("p", _fast_deadline(_config(max_poll_attempts=10_000)), trace=trace)

    assert trace.job_id == "job-1"
    assert trace.state is JobState.RUNNING
    assert len(provider.submit_calls) == 1
    assert provider.cancel_calls == []
    assert all(client.is_closed for client in provider.clients)


async def test_the_deadline_covers_a_download_that_never_ends() -> None:
    provider = ScriptedProvider(retrieves=[_never_returns])
    trace = JobTrace()

    with pytest.raises(TimeoutError):
        await provider.generate("p", _fast_deadline(_config()), trace=trace)

    assert trace.state is JobState.SUCCEEDED
    assert trace.job_id == "job-1"
    assert provider.cancel_calls == []


async def _never_returns() -> ProviderOutput:
    await _never()
    raise AssertionError("unreachable")


async def test_the_deadline_while_the_submission_is_in_flight_leaves_its_outcome_uncertain() -> None:
    async def _never_answers(_request: object) -> ProviderJob:
        await _never()
        raise AssertionError("unreachable")

    provider = ScriptedProvider(submits=[_never_answers], cancel_supported=True)
    trace = JobTrace()

    with pytest.raises(TimeoutError):
        await provider.generate("p", _fast_deadline(_config()), trace=trace)

    assert trace.job is None
    assert trace.submit_outcome is SubmitOutcome.UNCERTAIN
    assert "may have accepted the request" in job_runner.unresolved_job_note(trace)
    assert len(provider.submit_calls) == 1
    assert provider.cancel_calls == []


# --- abort ----------------------------------------------------------------------------------------------------------


async def test_an_abort_asks_a_provider_with_a_cancel_interface_to_cancel_once() -> None:
    provider = ScriptedProvider(polls=[JobStatus.running()], cancel_supported=True)
    trace = JobTrace()

    await _run_until(
        provider,
        _config(max_poll_attempts=10_000, poll_interval_seconds=0.005),
        trace,
        ready=lambda: provider.poll_calls >= 2,
    )

    assert provider.cancel_calls == [ProviderJob("job-1")]
    assert all(client.is_closed for client in provider.clients)


async def test_an_abort_sends_no_request_to_a_provider_without_a_cancel_interface(
    caplog: pytest.LogCaptureFixture,
) -> None:
    provider = ScriptedProvider(polls=[JobStatus.running()], cancel_supported=False)
    trace = JobTrace()

    with caplog.at_level(logging.WARNING, logger=job_runner.logger.name):
        await _run_until(
            provider,
            _config(max_poll_attempts=10_000, poll_interval_seconds=0.005),
            trace,
            ready=lambda: provider.poll_calls >= 2,
        )

    assert provider.cancel_calls == []
    assert "job-1 may still finish and be billed" in caplog.text


async def test_an_abort_does_not_wait_for_a_cancel_that_hangs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(job_runner, "UPSTREAM_CANCEL_TIMEOUT_SECONDS", 0.05)
    provider = ScriptedProvider(polls=[JobStatus.running()], cancel_supported=True, cancel_step=_never)
    trace = JobTrace()

    started = asyncio.get_running_loop().time()
    await _run_until(
        provider,
        _config(max_poll_attempts=10_000, poll_interval_seconds=0.005),
        trace,
        ready=lambda: provider.poll_calls >= 2,
    )

    assert asyncio.get_running_loop().time() - started < 1.0
    assert len(provider.cancel_calls) == 1


async def test_an_abort_still_propagates_when_the_cancel_request_fails() -> None:
    provider = ScriptedProvider(
        polls=[JobStatus.running()], cancel_supported=True, cancel_step=httpx.ConnectError("provider unreachable")
    )
    trace = JobTrace()

    await _run_until(
        provider,
        _config(max_poll_attempts=10_000, poll_interval_seconds=0.005),
        trace,
        ready=lambda: provider.poll_calls >= 2,
    )

    assert len(provider.cancel_calls) == 1


async def test_an_abort_after_the_job_finished_does_not_cancel_it() -> None:
    provider = ScriptedProvider(retrieves=[_never_returns], cancel_supported=True)
    trace = JobTrace()

    await _run_until(provider, _config(), trace, ready=lambda: provider.retrieve_calls >= 1)

    assert provider.cancel_calls == []
    assert trace.state is JobState.SUCCEEDED


async def test_an_abort_while_the_submission_is_in_flight_has_no_job_to_cancel(
    caplog: pytest.LogCaptureFixture,
) -> None:
    started = asyncio.Event()

    async def _hanging_submit(_request: object) -> ProviderJob:
        started.set()
        await _never()
        raise AssertionError("unreachable")

    provider = ScriptedProvider(submits=[_hanging_submit], cancel_supported=True)
    trace = JobTrace()

    with caplog.at_level(logging.WARNING, logger=job_runner.logger.name):
        await _run_until(provider, _config(), trace, ready=started.is_set)

    assert provider.cancel_calls == []
    assert trace.submit_outcome is SubmitOutcome.UNCERTAIN
    assert "may still have accepted the request" in caplog.text
