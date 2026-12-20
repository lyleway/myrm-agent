"""Runs one provider job from submission to the downloaded video.

The provider adapters speak each vendor's protocol (submit, poll, retrieve, cancel); this module owns the policy that
keeps a paid job from being paid for twice:

- The submission is the only step ever sent again, and only after a failure that proves the provider never took it.
- Polling and downloading repeat in place on the same job id when a read fails for a transient reason; a read the
  provider refuses ends the run at once instead of spinning until the deadline.
- Giving up (deadline, poll budget) leaves the job and its id to the caller; it never starts another job.
- A deadline or abort that cuts a submission off in flight leaves its outcome uncertain: the provider may have taken the
  request although no job id came back, as a provider that answers only once the video is done does whenever
  generation outlasts the deadline.
- An abort asks the provider to cancel the job, within a short bound, ignoring failures.

[INPUT]
- _media_shared.upstream_failures::classify_submit_failure / is_transient_read_failure (POS: shared failure classification)
- models::VideoRequest, ProviderJob, JobTrace, JobState (POS: the data one run passes between its phases)
- providers.base::VideoGenerationProvider (POS: the adapter hooks this runner drives; type-checking only)

[OUTPUT]
- run_video_job(): drive one provider through submit, wait and retrieve, filling the caller's JobTrace
- unresolved_job_note(): the sentence that tells a failed run's reader what became of its upstream job
- UPSTREAM_CANCEL_TIMEOUT_SECONDS: bound on the upstream cancel request an abort sends

[POS]
Called by ``VideoGenerationProvider.generate``; ``VideoGenerator`` reads the trace it fills to name the job in failures.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.llms._media_shared.upstream_failures import (
    SubmitOutcome,
    classify_submit_failure,
    is_transient_read_failure,
)

from .models import JobState, JobTrace, ProviderJob, VideoGenerationConfig, VideoRequest

if TYPE_CHECKING:
    import httpx

    from .providers.base import ProviderOutput, VideoGenerationProvider

logger = logging.getLogger(__name__)

# A submission refused by the network is sent again after this many seconds times the attempt number.
_RESEND_STEP_SECONDS = 2.0
# A status endpoint that fails this many reads in a row is unreachable; the job's id is reported instead of waiting on it.
_MAX_CONSECUTIVE_READ_FAILURES = 5
_RETRIEVE_ATTEMPTS = 3
_RETRIEVE_STEP_SECONDS = 2.0
# An abort must not wait on a hung provider: callers give a run only a few seconds to wind down.
UPSTREAM_CANCEL_TIMEOUT_SECONDS = 3.0


async def run_video_job(
    provider: VideoGenerationProvider,
    request: VideoRequest,
    trace: JobTrace,
) -> ProviderOutput:
    """Submit ``request``, wait for the job and download its video within the provider's run deadline.

    The deadline raises ``TimeoutError`` and leaves the job running upstream (its id is in ``trace``); a cancellation
    (user abort, worker shutdown) asks the provider to cancel a job that has not finished, then propagates.
    """
    config = request.config
    client = provider.open_client(config)
    try:
        try:
            async with asyncio.timeout(provider.run_deadline_seconds(config)):
                job = await _submit(provider, client, request, trace)
                completed = await _await_completion(provider, client, job, config, trace)
                if config.progress_callback:
                    await config.progress_callback("Generation complete, downloading video...")
                return await _retrieve(provider, client, job, completed, config)
        except asyncio.CancelledError:
            await _cancel_upstream(provider, client, config, trace)
            raise
    finally:
        await client.aclose()


def unresolved_job_note(trace: JobTrace) -> str:
    """The sentence a failed run appends to its error: what its upstream job left behind, and not to resubmit blindly."""
    if trace.state is JobState.FAILED:
        return ""
    if trace.job is None:
        if trace.submit_outcome is SubmitOutcome.UNCERTAIN:
            return " The provider may have accepted the request although no job id came back; do not resubmit it right away."
        return ""
    label = f"Provider job {trace.job_id}" if trace.job_id else "The provider's job"
    if trace.state is JobState.SUCCEEDED:
        return f" {label} finished upstream but no usable video came back from it, and it may have been billed; do not resubmit it right away."
    return f" {label} was accepted and may still finish and be billed; do not resubmit it right away."


async def _submit(
    provider: VideoGenerationProvider,
    client: httpx.AsyncClient,
    request: VideoRequest,
    trace: JobTrace,
) -> ProviderJob:
    config = request.config
    attempt = 0
    while True:
        try:
            job = await provider.submit(client, request)
        except asyncio.CancelledError:
            # Cut off in flight by the deadline or an abort: nobody knows whether the provider took the request.
            trace.submit_outcome = SubmitOutcome.UNCERTAIN
            raise
        except Exception as exc:
            outcome = classify_submit_failure(exc)
            trace.submit_outcome = outcome
            if outcome is not SubmitOutcome.NOT_ACCEPTED or attempt >= config.max_retries:
                raise
            attempt += 1
            delay = _RESEND_STEP_SECONDS * attempt
            logger.warning(
                "Video submission to %s was never accepted (%s); sending it again in %.1fs (%d/%d)",
                provider.provider_id,
                type(exc).__name__,
                delay,
                attempt,
                config.max_retries,
            )
            await asyncio.sleep(delay)
            continue
        trace.job = job
        trace.submit_outcome = None
        return job


async def _await_completion(
    provider: VideoGenerationProvider,
    client: httpx.AsyncClient,
    job: ProviderJob,
    config: VideoGenerationConfig,
    trace: JobTrace,
) -> dict[str, object]:
    """Poll until the job succeeds, returning the provider's answer; a failed job raises, an unread one times out."""
    read_failures = 0
    for attempt in range(config.max_poll_attempts):
        try:
            status = await provider.poll(client, job, config)
        except Exception as exc:
            read_failures += 1
            if not is_transient_read_failure(exc) or read_failures >= _MAX_CONSECUTIVE_READ_FAILURES:
                raise
            logger.warning(
                "Status read of %s job %s failed (%s); reading it again",
                provider.provider_id,
                job.job_id,
                type(exc).__name__,
            )
        else:
            read_failures = 0
            trace.state = status.state
            if status.state is JobState.SUCCEEDED:
                return status.payload
            if status.state is JobState.FAILED:
                raise RuntimeError(status.message)
        if attempt + 1 < config.max_poll_attempts:
            await asyncio.sleep(config.poll_interval_seconds)
    job_label = f" {job.job_id}" if job.job_id else ""
    raise TimeoutError(f"{provider.display_name} video generation{job_label} did not finish in time")


async def _retrieve(
    provider: VideoGenerationProvider,
    client: httpx.AsyncClient,
    job: ProviderJob,
    completed: dict[str, object],
    config: VideoGenerationConfig,
) -> ProviderOutput:
    """Download the finished job's video; the download is read-only, so a transient failure repeats on the same job."""
    attempt = 0
    while True:
        try:
            return await provider.retrieve(client, job, completed, config)
        except Exception as exc:
            attempt += 1
            if not is_transient_read_failure(exc) or attempt >= _RETRIEVE_ATTEMPTS:
                raise
            logger.warning(
                "Download of %s job %s failed (%s); downloading it again (%d/%d)",
                provider.provider_id,
                job.job_id,
                type(exc).__name__,
                attempt,
                _RETRIEVE_ATTEMPTS - 1,
            )
            await asyncio.sleep(_RETRIEVE_STEP_SECONDS * attempt)


async def _cancel_upstream(
    provider: VideoGenerationProvider,
    client: httpx.AsyncClient,
    config: VideoGenerationConfig,
    trace: JobTrace,
) -> None:
    """Best effort: ask the provider to cancel the job an abort leaves behind; never raises, never waits long."""
    job = trace.job
    if job is None:
        if trace.submit_outcome is not SubmitOutcome.NOT_ACCEPTED:
            logger.warning(
                "Video generation on %s was aborted before the provider returned a job id; it may still have accepted the request",
                provider.provider_id,
            )
        return
    if trace.state in (JobState.SUCCEEDED, JobState.FAILED):
        return
    try:
        async with asyncio.timeout(UPSTREAM_CANCEL_TIMEOUT_SECONDS):
            requested = await provider.cancel(client, job, config)
    except Exception:
        logger.warning("Cancelling %s job %s upstream failed", provider.provider_id, job.job_id, exc_info=True)
        return
    if requested:
        logger.info("Asked %s to cancel job %s", provider.provider_id, job.job_id)
    else:
        logger.warning(
            "%s has no cancel interface: job %s may still finish and be billed",
            provider.provider_id,
            job.job_id,
        )
