"""Abstract base class and registry for video generation providers.

[INPUT]
- job_runner::run_video_job (POS: the policy that drives a provider's hooks through one paid job)
- models::VideoRequest, ProviderJob, JobStatus, JobTrace (POS: the data one run passes between its phases)

[OUTPUT]
- ModelInfo: Metadata for a model supported by a video generation provider.
- ProviderOutput: Return type for VideoGenerationProvider.generate().
- VideoGenerationProvider: Abstract base class for a video generation provider.
- ProviderRegistry: Thread-safe registry for video generation providers.

[POS]
Abstract base class and registry for video generation providers. An adapter implements the vendor protocol as four
hooks; the job runner drives them, so retry, deadline and cancel policy is written once for every provider.
"""

from __future__ import annotations

import logging
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar, final

from ..job_runner import run_video_job
from ..models import JobTrace, ProviderCapabilities, VideoAsset, VideoRequest

if TYPE_CHECKING:
    import httpx

    from ..models import JobStatus, ProviderJob, VideoGenerationConfig

logger = logging.getLogger(__name__)

# One status or result read must not block the poll loop for the whole run deadline: a read that hangs is repeated.
_READ_TIMEOUT_SECONDS = 60.0


@dataclass(frozen=True, slots=True)
class ModelInfo:
    """Metadata for a model supported by a video generation provider."""

    id: str
    display_name: str


@dataclass(frozen=True, slots=True)
class ProviderOutput:
    """Return type for VideoGenerationProvider.generate().

    Wraps the list of assets with optional provider-side metadata like
    revised_prompt (returned by providers that rewrite the user prompt).
    """

    assets: list[VideoAsset]
    revised_prompt: str | None = None
    provider_metadata: dict[str, object] = field(default_factory=dict)


class VideoGenerationProvider(ABC):
    """Abstract base class for a video generation provider.

    A provider encapsulates one vendor's asynchronous protocol as four hooks: ``submit`` sends the paid request,
    ``poll`` reads the job, ``retrieve`` downloads the result and ``cancel`` asks the vendor to stop the job. The hooks
    carry no retry, deadline or cancellation policy; ``generate`` hands them to the job runner, which owns it.

    Providers are stateless singletons registered in the ProviderRegistry.
    Per-request state (API keys, timeouts) flows through VideoGenerationConfig.
    """

    # A provider whose one call answers only once the whole video exists cannot be given less time than that call
    # takes: a shorter deadline throws away a video that is already being generated. 0 leaves the run deadline to the
    # config's ``timeout_seconds``.
    MIN_RUN_DEADLINE_SECONDS: ClassVar[int] = 0

    @property
    @abstractmethod
    def provider_id(self) -> str:
        """Unique identifier for this provider (e.g. 'openai', 'google')."""

    @property
    @abstractmethod
    def display_name(self) -> str:
        """Human-readable display name (e.g. 'Google Gemini Omni')."""

    @property
    @abstractmethod
    def default_model(self) -> str:
        """Default model ID when none is specified."""

    @property
    @abstractmethod
    def supported_models(self) -> tuple[ModelInfo, ...]:
        """All models this provider can serve. First entry is the default."""

    @property
    @abstractmethod
    def capabilities(self) -> ProviderCapabilities:
        """Declarative capability profile for this provider."""

    @abstractmethod
    def open_client(self, config: VideoGenerationConfig) -> httpx.AsyncClient:
        """Build the HTTP client every phase of one run shares; raise ``ValueError`` when credentials are missing."""

    @abstractmethod
    async def submit(self, client: httpx.AsyncClient, request: VideoRequest) -> ProviderJob:
        """Send the paid generation request once and return the job the provider accepted.

        The runner sends it again only after a failure that proves the provider never took it, so an adapter does
        not retry and sends ``request.idempotency_key`` where the vendor documents an idempotency header.
        """

    @abstractmethod
    async def poll(self, client: httpx.AsyncClient, job: ProviderJob, config: VideoGenerationConfig) -> JobStatus:
        """Read the job's state once; a failed read raises and the runner decides whether to read again."""

    @abstractmethod
    async def retrieve(
        self,
        client: httpx.AsyncClient,
        job: ProviderJob,
        completed: dict[str, object],
        config: VideoGenerationConfig,
    ) -> ProviderOutput:
        """Download the finished job's video(s) from ``completed``, the answer of the successful poll.

        Read-only and repeatable: the runner calls it again on the same job after a transient failure.
        """

    async def cancel(self, client: httpx.AsyncClient, job: ProviderJob, config: VideoGenerationConfig) -> bool:
        """Ask the vendor to cancel the job; ``False`` (nothing sent) when the vendor documents no cancel interface."""
        return False

    @final
    async def generate(
        self,
        prompt: str,
        config: VideoGenerationConfig,
        *,
        model: str | None = None,
        duration_seconds: int | None = None,
        aspect_ratio: str | None = None,
        resolution: str | None = None,
        enable_audio: bool | None = None,
        reference_images: list[bytes] | None = None,
        reference_videos: list[bytes] | None = None,
        extra_params: dict[str, object] | None = None,
        trace: JobTrace | None = None,
    ) -> ProviderOutput:
        """Generate video(s) from a text prompt: submit once, wait on the accepted job, download its result.

        ``trace`` receives the upstream job as soon as it is accepted, so a caller can name it even when the run
        raises.
        """
        request = VideoRequest(
            prompt=prompt,
            config=config,
            idempotency_key=str(uuid.uuid4()),
            model=model,
            duration_seconds=duration_seconds,
            aspect_ratio=aspect_ratio,
            resolution=resolution,
            enable_audio=enable_audio,
            reference_images=reference_images,
            reference_videos=reference_videos,
            extra_params=extra_params,
        )
        return await run_video_job(self, request, trace if trace is not None else JobTrace())

    @staticmethod
    def require_api_key(config: VideoGenerationConfig, missing: str) -> str:
        """The config's API key; ``ValueError(missing)`` when none is set."""
        api_key = config.api_key.get_secret_value() if config.api_key else ""
        if not api_key:
            raise ValueError(missing)
        return api_key

    def run_deadline_seconds(self, config: VideoGenerationConfig) -> float:
        """Deadline of one run (submission, waiting and download): the config's ``timeout_seconds``, never below the minimum."""
        return float(max(config.timeout_seconds, self.MIN_RUN_DEADLINE_SECONDS))

    @staticmethod
    def read_timeout(config: VideoGenerationConfig) -> float:
        """Timeout of one status or result read: short enough that a hung read is repeated well before the deadline."""
        return min(float(config.timeout_seconds), _READ_TIMEOUT_SECONDS)

    async def health_check(self, config: VideoGenerationConfig) -> bool:
        """Optional lightweight availability probe.

        Default implementation returns True (skip check).
        Providers can override to verify API key / endpoint reachability.
        """
        return True


class ProviderRegistry:
    """Thread-safe registry for video generation providers.

    Providers are registered by their provider_id and resolved at runtime.
    Supports both built-in and user-registered providers.
    """

    __slots__ = ("_providers",)

    def __init__(self) -> None:
        self._providers: dict[str, VideoGenerationProvider] = {}

    def register(self, provider: VideoGenerationProvider) -> None:
        pid = provider.provider_id
        if pid in self._providers:
            logger.warning("Overwriting video provider '%s'", pid)
        self._providers[pid] = provider

    def get(self, provider_id: str) -> VideoGenerationProvider | None:
        return self._providers.get(provider_id)

    def serves(self, provider_id: str, model_id: str) -> bool:
        """True when ``provider_id`` is registered and lists ``model_id`` among its models."""
        provider = self._providers.get(provider_id)
        return provider is not None and any(model.id == model_id for model in provider.supported_models)

    def list_providers(self) -> list[dict[str, object]]:
        result: list[dict[str, object]] = []
        for p in self._providers.values():
            caps = p.capabilities
            info: dict[str, object] = {
                "id": p.provider_id,
                "name": p.display_name,
                "default_model": p.default_model,
                "models": [{"id": m.id, "name": m.display_name} for m in p.supported_models],
                "supports_audio": caps.supports_audio,
                "supports_image_input": caps.max_input_images > 0,
                "supports_video_input": caps.max_input_videos > 0,
                "max_duration_seconds": caps.max_duration_seconds,
            }
            mc = caps.mode_capabilities
            if mc:
                modes: dict[str, object] = {}
                for mode_name, mode_cap in (
                    ("text_to_video", mc.generate),
                    ("image_to_video", mc.image_to_video),
                    ("video_to_video", mc.video_to_video),
                ):
                    if mode_cap is None:
                        continue
                    detail: dict[str, object] = {"supported": True}
                    if mode_cap.supported_aspect_ratios:
                        detail["aspect_ratios"] = list(mode_cap.supported_aspect_ratios)
                    if mode_cap.supported_durations:
                        detail["durations"] = list(mode_cap.supported_durations)
                    if mode_cap.max_duration_seconds is not None:
                        detail["max_duration"] = mode_cap.max_duration_seconds
                    if mode_cap.supported_sizes:
                        detail["sizes"] = [f"{s.width}x{s.height}" for s in mode_cap.supported_sizes]
                    modes[mode_name] = detail
                info["supported_modes"] = modes
            result.append(info)
        return result

    def __contains__(self, provider_id: str) -> bool:
        return provider_id in self._providers

    def __len__(self) -> int:
        return len(self._providers)
