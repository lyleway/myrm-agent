"""Data types for the video generation module.

[OUTPUT]
- VideoGenerationConfig: Video generation service configuration
- VideoRequest: One generation request as every phase of a provider run sees it
- ProviderJob / JobStatus / JobState: The upstream job a provider accepted and what a read of it reports
- JobTrace: What a run reports about its upstream job to the engine, however the run ends
- VideoResult: Structured result from a video generation request
- ProviderCapabilities: Declarative capability profile for a video provider
- FailoverAttempt: Record of a single provider attempt during failover
- MediaCallback: Async callback that stores a generated video and returns its stable reference
- VideoGenerationError: Exception raised when all providers fail or a generated video cannot be persisted
- OverrideIgnored: Record of an override parameter ignored by the provider

[POS]
Pure data types with no business logic. Mirrors the image module's
models.py architecture for consistency.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic.alias_generators import to_camel

from myrm_agent_harness.core.config.gateway import ToolGatewayConfig
from myrm_agent_harness.toolkits.llms._media_shared.types import (
    NormalizationRecord,
    ProviderModeCapabilities,
)
from myrm_agent_harness.toolkits.llms._media_shared.upstream_failures import SubmitOutcome


class MediaMeta:
    """Metadata passed alongside video bytes during persistence."""

    __slots__ = ("duration_seconds", "model", "prompt", "provider", "resolution")

    def __init__(
        self,
        prompt: str | None = None,
        model: str | None = None,
        provider: str | None = None,
        duration_seconds: float | None = None,
        resolution: str | None = None,
    ) -> None:
        self.prompt = prompt
        self.model = model
        self.provider = provider
        self.duration_seconds = duration_seconds
        self.resolution = resolution


MediaCallback = Callable[[bytes, str, MediaMeta], Awaitable[str]]
"""Async callback: (video_bytes, mime_type, metadata) -> stable reference of the stored video.

The reference is an opaque, non-empty string the business layer can resolve later (for example ``media://<id>``).
The callback raises when it cannot store the video; the generator then fails the generation.
Framework defines the interface; business layer injects the implementation.
"""


class VideoResolution(StrEnum):
    """Standard video resolution presets."""

    P480 = "480P"
    P720 = "720P"
    P1080 = "1080P"


SUPPORTED_ASPECT_RATIOS = frozenset(
    {
        "1:1",
        "2:3",
        "3:2",
        "3:4",
        "4:3",
        "4:5",
        "5:4",
        "9:16",
        "16:9",
        "21:9",
    }
)


@dataclass(frozen=True, slots=True)
class ProviderCapabilities:
    """Declarative capability profile for a video generation provider.

    Used by the generator to auto-sanitize request parameters:
    unsupported overrides are silently ignored and reported to the caller.

    mode_capabilities provides per-mode (T2V/I2V/V2V) capability declarations
    with supported aspect ratios, sizes, and durations. When populated, the
    generator uses normalization instead of simple accept/ignore logic.
    """

    max_videos: int = 1
    max_input_images: int = 0
    max_input_videos: int = 0
    max_duration_seconds: int | None = None
    supported_durations: tuple[int, ...] | None = None
    supported_durations_by_model: dict[str, tuple[int, ...]] | None = None
    supports_size: bool = False
    supports_aspect_ratio: bool = False
    supports_resolution: bool = False
    supports_audio: bool = False
    supports_watermark: bool = False
    mode_capabilities: ProviderModeCapabilities | None = None


@dataclass(frozen=True, slots=True)
class OverrideIgnored:
    """Record of an override parameter ignored because the provider
    does not support it."""

    key: str
    value: str | bool


@dataclass(frozen=True, slots=True)
class FailoverAttempt:
    """Record of a single provider/model attempt during failover."""

    provider: str
    model: str
    error: str
    latency_ms: float = 0.0
    job_id: str | None = None


@dataclass(frozen=True, slots=True)
class VideoAsset:
    """A single generated video asset."""

    data: bytes
    mime_type: str
    filename: str | None = None
    metadata: dict[str, object] | None = None


@dataclass(frozen=True, slots=True)
class VideoResult:
    """Result from a video generation request."""

    videos: list[VideoAsset]
    provider: str
    model: str
    latency_ms: float = 0.0
    persisted_refs: list[str] = field(default_factory=list)
    attempts: list[FailoverAttempt] = field(default_factory=list)
    ignored_overrides: list[OverrideIgnored] = field(default_factory=list)
    normalizations: list[NormalizationRecord] = field(default_factory=list)
    revised_prompt: str | None = None
    metadata: dict[str, object] | None = None
    job_id: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Export as a serializable dictionary for tool output."""
        out: dict[str, object] = {
            "provider": self.provider,
            "model": self.model,
            "count": len(self.videos),
            "latency_ms": round(self.latency_ms),
        }
        if self.job_id:
            out["job_id"] = self.job_id
        if self.persisted_refs:
            out["video_urls"] = self.persisted_refs
        if self.ignored_overrides:
            out["ignored_overrides"] = [{"key": o.key, "value": o.value} for o in self.ignored_overrides]
        if self.normalizations:
            out["normalizations"] = [
                {"field": n.field, "requested": n.requested, "applied": n.applied, "reason": n.reason}
                for n in self.normalizations
            ]
        if self.revised_prompt:
            out["revised_prompt"] = self.revised_prompt
        if self.attempts:
            out["failover_attempts"] = [
                {
                    "provider": a.provider,
                    "model": a.model,
                    "error": a.error,
                    **({"job_id": a.job_id} if a.job_id else {}),
                }
                for a in self.attempts
            ]
        return out


class VideoGenerationConfig(BaseModel):
    """Video generation service configuration."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    provider: str = Field(description="Primary video generation provider ID")
    model: str = Field(description="Primary model within the provider")
    api_key: SecretStr | None = Field(default=None, description="API key (protected from logging)")
    base_url: str | None = Field(default=None, description="Custom API base URL")
    timeout_seconds: int = Field(
        default=300,
        description="Deadline for one provider run: submission, waiting for the job and downloading the video",
    )
    poll_interval_seconds: float = Field(default=3.0, description="Polling interval for async providers")
    max_poll_attempts: int = Field(default=120, description="Maximum poll attempts before timeout")
    max_retries: int = Field(
        default=1,
        ge=0,
        le=3,
        description="Max times a submission is sent again after a failure that proves the provider never accepted it",
    )
    fallback_configs: list[VideoGenerationConfig] = Field(
        default_factory=list,
        description="Ordered fallback provider/model configs when primary fails",
    )
    gateway_config: ToolGatewayConfig | None = Field(
        default=None,
        description="Unified gateway configuration for proxying and billing",
    )
    default_aspect_ratio: str | None = Field(default=None, description="Default aspect ratio (e.g. '16:9')")
    default_resolution: str | None = Field(default=None, description="Default resolution (e.g. '720P')")
    default_duration_seconds: int | None = Field(default=None, description="Default video duration in seconds")
    media_callback: MediaCallback | None = Field(
        default=None,
        exclude=True,
        description="Async callback that stores each generated video and returns its stable reference",
    )
    max_download_bytes: int = Field(default=200 * 1024 * 1024, description="Max video download size (200MB)")
    progress_callback: Callable[[str], Awaitable[None]] | None = Field(
        default=None,
        exclude=True,
        description="Async callback for reporting generation progress",
    )

    def run_chain(self, provider_id: str | None = None, model: str | None = None) -> list[VideoGenerationConfig]:
        """The configs one request tries in order: an explicit provider or model replaces the primary, then the fallbacks.

        The generator runs this chain and the enqueue adapter sizes the worker's deadline from it, so both read the
        same list.
        """
        if not (provider_id or model):
            return [self, *self.fallback_configs]
        overrides = {
            key: value for key, value in {"provider": provider_id, "model": model}.items() if value is not None
        }
        return [self.model_copy(update=overrides), *self.fallback_configs]


@dataclass(frozen=True, slots=True)
class VideoRequest:
    """One generation request as every phase of a provider run sees it.

    ``idempotency_key`` is minted once per logical request, so a submission sent again after a failure that proves
    the provider never took it carries the same key.
    """

    prompt: str
    config: VideoGenerationConfig
    idempotency_key: str
    model: str | None = None
    duration_seconds: int | None = None
    aspect_ratio: str | None = None
    resolution: str | None = None
    enable_audio: bool | None = None
    reference_images: list[bytes] | None = None
    reference_videos: list[bytes] | None = None
    extra_params: dict[str, object] | None = None


class JobState(StrEnum):
    """Where a provider's job stood at the last read."""

    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ProviderJob:
    """The upstream job a provider accepted: the id every later read and the cancel request work from.

    ``context`` holds what a provider needs besides the id (for example the status URL it returned). Its values are
    plain strings, so a job can be stored and picked up again later.
    """

    job_id: str
    context: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class JobStatus:
    """What one read of a job reports: its state, the provider's answer once it succeeded, the reason once it failed."""

    state: JobState
    payload: dict[str, object] = field(default_factory=dict)
    message: str = ""

    @classmethod
    def running(cls) -> JobStatus:
        return cls(JobState.RUNNING)

    @classmethod
    def succeeded(cls, payload: dict[str, object]) -> JobStatus:
        return cls(JobState.SUCCEEDED, payload=payload)

    @classmethod
    def failed(cls, message: str) -> JobStatus:
        return cls(JobState.FAILED, message=message)


@dataclass(slots=True)
class JobTrace:
    """What a provider run reports about its upstream job, so the engine can name the job however the run ends.

    ``submit_outcome`` is the classification of the last failed submission; it stays ``None`` once a job was accepted.
    """

    job: ProviderJob | None = None
    state: JobState | None = None
    submit_outcome: SubmitOutcome | None = None

    @property
    def job_id(self) -> str | None:
        """The accepted job's id, or ``None`` when no job exists or the provider returned the video directly."""
        return self.job.job_id if self.job and self.job.job_id else None

    @property
    def unresolved_job_id(self) -> str | None:
        """The accepted job's id unless the job failed upstream: a failed job leaves nothing running or billable."""
        return None if self.state is JobState.FAILED else self.job_id


class VideoGenerationError(Exception):
    """Raised when video generation fails.

    ``job_id`` names the upstream job the failure left behind (still running or already billed), when there is one.
    """

    def __init__(self, message: str, *, latency_ms: float = 0.0, job_id: str | None = None) -> None:
        super().__init__(message)
        self.latency_ms = latency_ms
        self.job_id = job_id


class ModerationBlockedError(VideoGenerationError):
    """Raised when video generation is blocked by provider content moderation or safety policy."""

    def __init__(
        self,
        message: str,
        *,
        violation_reason: str | None = None,
        latency_ms: float = 0.0,
    ) -> None:
        super().__init__(message, latency_ms=latency_ms)
        self.violation_reason = violation_reason
