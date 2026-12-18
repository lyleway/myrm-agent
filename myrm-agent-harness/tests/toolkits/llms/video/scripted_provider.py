"""A video provider whose every phase is scripted, for tests of the job runner and the engines above it.

[POS]
Test double of ``VideoGenerationProvider``: each hook plays the next scripted step (return a value, raise, or await a
callable) and records what was asked of it, so a test can assert how often the runner submitted, read, downloaded and
cancelled.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Awaitable, Callable, Sequence

import httpx

from myrm_agent_harness.toolkits.llms.video.models import (
    JobStatus,
    ProviderCapabilities,
    ProviderJob,
    VideoAsset,
    VideoGenerationConfig,
    VideoRequest,
)
from myrm_agent_harness.toolkits.llms.video.providers.base import ModelInfo, ProviderOutput, VideoGenerationProvider

MP4 = b"\x00\x00\x00\x20ftypisom" + b"\x00" * 32

SubmitStep = ProviderJob | BaseException | Callable[[VideoRequest], Awaitable[ProviderJob]]
PollStep = JobStatus | BaseException | Callable[[], Awaitable[JobStatus]]
RetrieveStep = ProviderOutput | BaseException | Callable[[], Awaitable[ProviderOutput]]
CancelStep = BaseException | Callable[[], Awaitable[None]] | None


def mp4_output() -> ProviderOutput:
    return ProviderOutput(assets=[VideoAsset(data=MP4, mime_type="video/mp4", filename="v.mp4", metadata={})])


def status_error(status: int, method: str = "GET") -> httpx.HTTPStatusError:
    """The error ``raise_for_status`` raises for a response with this status."""
    request = httpx.Request(method, "https://provider.example/v1/jobs")
    return httpx.HTTPStatusError(f"HTTP {status}", request=request, response=httpx.Response(status, request=request))


class ScriptedProvider(VideoGenerationProvider):
    """Plays scripted steps; a poll script repeats its last step, the others must not be asked for more than scripted."""

    def __init__(
        self,
        *,
        submits: Sequence[SubmitStep] = (ProviderJob("job-1"),),
        polls: Sequence[PollStep] = (JobStatus.succeeded({}),),
        retrieves: Sequence[RetrieveStep] = (),
        cancel_supported: bool = False,
        cancel_step: CancelStep = None,
        provider_id: str = "scripted",
    ) -> None:
        self._provider_id = provider_id
        self._submits = deque(submits)
        self._polls = deque(polls)
        self._retrieves = deque(retrieves or [mp4_output()])
        self._cancel_supported = cancel_supported
        self._cancel_step = cancel_step
        self.clients: list[httpx.AsyncClient] = []
        self.submit_calls: list[VideoRequest] = []
        self.poll_calls = 0
        self.retrieve_calls = 0
        self.cancel_calls: list[ProviderJob] = []

    @property
    def provider_id(self) -> str:
        return self._provider_id

    @property
    def display_name(self) -> str:
        return "Scripted"

    @property
    def default_model(self) -> str:
        return "m"

    @property
    def supported_models(self) -> tuple[ModelInfo, ...]:
        return ()

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities()

    def open_client(self, config: VideoGenerationConfig) -> httpx.AsyncClient:
        client = httpx.AsyncClient()
        self.clients.append(client)
        return client

    async def submit(self, client: httpx.AsyncClient, request: VideoRequest) -> ProviderJob:
        self.submit_calls.append(request)
        step = self._submits.popleft()
        if isinstance(step, BaseException):
            raise step
        if isinstance(step, ProviderJob):
            return step
        return await step(request)

    async def poll(self, client: httpx.AsyncClient, job: ProviderJob, config: VideoGenerationConfig) -> JobStatus:
        self.poll_calls += 1
        step = self._polls.popleft() if len(self._polls) > 1 else self._polls[0]
        if isinstance(step, BaseException):
            raise step
        if isinstance(step, JobStatus):
            return step
        return await step()

    async def retrieve(
        self,
        client: httpx.AsyncClient,
        job: ProviderJob,
        completed: dict[str, object],
        config: VideoGenerationConfig,
    ) -> ProviderOutput:
        self.retrieve_calls += 1
        step = self._retrieves.popleft() if len(self._retrieves) > 1 else self._retrieves[0]
        if isinstance(step, BaseException):
            raise step
        if isinstance(step, ProviderOutput):
            return step
        return await step()

    async def cancel(self, client: httpx.AsyncClient, job: ProviderJob, config: VideoGenerationConfig) -> bool:
        if not self._cancel_supported:
            return False
        self.cancel_calls.append(job)
        if isinstance(self._cancel_step, BaseException):
            raise self._cancel_step
        if self._cancel_step is not None:
            await self._cancel_step()
        return True
