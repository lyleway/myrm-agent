"""Video generation orchestrator.

Handles multi-provider failover, content normalization, and task lifecycle.

[INPUT]
- _overrides::sanitize_overrides (POS: Pure function that fits request params to a provider's declared capabilities)
- _helpers::moderation_block, safe_truncate, validate_video_content (POS: failure classification, message formatting, content validation)
- job_runner::unresolved_job_note (POS: tells a failure's reader what became of the upstream job)
- providers.base::ProviderRegistry (POS: provider lookup by id)

[OUTPUT]
- VideoGenerator: Video generation with failover and override sanitization.

[POS]
Video generation orchestrator. A config gets exactly one provider run; a failed run is never repeated on the same
provider (the provider's own job policy decides what may be resent), it falls over to the next config instead.
"""

from __future__ import annotations

import logging
import time
from dataclasses import replace

from ._helpers import moderation_block, safe_truncate, validate_video_content
from ._overrides import sanitize_overrides
from .job_runner import unresolved_job_note
from .models import (
    FailoverAttempt,
    JobTrace,
    MediaMeta,
    ModerationBlockedError,
    VideoGenerationConfig,
    VideoGenerationError,
    VideoResult,
)
from .providers.base import ProviderRegistry, VideoGenerationProvider

logger = logging.getLogger(__name__)

# The summary of a failed chain names every attempt, including the job each one left behind.
_ALL_FAILED_ERRORS_MAX_LEN = 2000


class VideoGenerator:
    """Video generation with failover and override sanitization.

    Lifecycle:
    1. Resolve provider/model from config chain
    2. Sanitize request params against provider capabilities
    3. Run provider.generate() once: it submits the paid job once and waits on that job
    4. On failure, try next fallback config; the failure names the upstream job it left behind
    5. Persist the winning result via media_callback (fail-closed: a video that cannot be stored fails the call)
    """

    __slots__ = ("_call_count", "_config", "_error_count", "_registry", "_total_latency_ms")

    def __init__(self, config: VideoGenerationConfig, registry: ProviderRegistry) -> None:
        self._config = config
        self._registry = registry
        self._call_count = 0
        self._error_count = 0
        self._total_latency_ms = 0.0

    @property
    def call_count(self) -> int:
        return self._call_count

    @property
    def error_count(self) -> int:
        return self._error_count

    @property
    def total_latency_ms(self) -> float:
        return self._total_latency_ms

    async def generate(
        self,
        prompt: str,
        *,
        provider_id: str | None = None,
        model: str | None = None,
        duration_seconds: int | None = None,
        aspect_ratio: str | None = None,
        resolution: str | None = None,
        enable_audio: bool | None = None,
        reference_images: list[bytes] | None = None,
        reference_videos: list[bytes] | None = None,
        extra_params: dict[str, object] | None = None,
    ) -> VideoResult:
        """Generate video with ordered failover across provider configs.

        Priority chain: explicit args → primary config → fallback configs.
        Unsupported overrides are silently dropped and reported in the result.
        Each config's run is bounded by its own config.timeout_seconds, covering submission, waiting and download.
        """
        configs = self._build_config_chain(provider_id, model)
        attempts: list[FailoverAttempt] = []
        self._call_count += 1

        for idx, cfg in enumerate(configs):
            provider = self._registry.get(cfg.provider)
            if not provider:
                attempts.append(
                    FailoverAttempt(
                        provider=cfg.provider,
                        model=cfg.model,
                        error=f"Provider '{cfg.provider}' not registered",
                    )
                )
                continue

            effective_model = cfg.model or provider.default_model
            try:
                result = await self._attempt(
                    prompt=prompt,
                    config=cfg,
                    provider=provider,
                    model_id=effective_model,
                    duration_seconds=duration_seconds,
                    aspect_ratio=aspect_ratio,
                    resolution=resolution,
                    enable_audio=enable_audio,
                    reference_images=reference_images,
                    reference_videos=reference_videos,
                    extra_params=extra_params,
                )

            except ModerationBlockedError:
                self._error_count += 1
                logger.warning(
                    "Video generation blocked by content moderation on %s/%s; aborting failover.",
                    cfg.provider,
                    effective_model,
                )
                raise

            except VideoGenerationError as e:
                attempts.append(
                    FailoverAttempt(
                        provider=cfg.provider,
                        model=effective_model,
                        error=str(e),
                        latency_ms=e.latency_ms,
                        job_id=e.job_id,
                    )
                )
                if idx < len(configs) - 1:
                    next_cfg = configs[idx + 1]
                    logger.warning(
                        "Video generation %s/%s failed, falling back to %s/%s",
                        cfg.provider,
                        effective_model,
                        next_cfg.provider,
                        next_cfg.model,
                    )
                    continue

                self._error_count += 1
                all_errors = "; ".join(f"[{a.provider}/{a.model}] {a.error}" for a in attempts)
                raise VideoGenerationError(
                    f"All {len(configs)} provider(s) failed. Attempts: {safe_truncate(all_errors, _ALL_FAILED_ERRORS_MAX_LEN)}",
                    latency_ms=sum(a.latency_ms for a in attempts),
                ) from e

            else:
                # Outside the try: a storage failure is not a provider failure, so it never triggers a fallback.
                self._total_latency_ms += result.latency_ms
                return await self._persist(replace(result, attempts=attempts), prompt)

        self._error_count += 1
        raise VideoGenerationError("No video providers configured or registered")

    def _build_config_chain(
        self,
        provider_id: str | None,
        model: str | None,
    ) -> list[VideoGenerationConfig]:
        """Build ordered list of configs to try: explicit → primary → fallbacks."""
        if provider_id or model:
            override = self._config.model_copy(
                update={k: v for k, v in {"provider": provider_id, "model": model}.items() if v is not None}
            )
            return [override, *self._config.fallback_configs]
        return [self._config, *self._config.fallback_configs]

    async def _attempt(
        self,
        *,
        prompt: str,
        config: VideoGenerationConfig,
        provider: VideoGenerationProvider,
        model_id: str,
        duration_seconds: int | None,
        aspect_ratio: str | None,
        resolution: str | None,
        enable_audio: bool | None,
        reference_images: list[bytes] | None,
        reference_videos: list[bytes] | None,
        extra_params: dict[str, object] | None,
    ) -> VideoResult:
        """Run the provider once; a failure names the upstream job the run left behind."""
        provider_id = config.provider
        sanitized, ignored, normalizations = sanitize_overrides(
            provider.capabilities,
            provider_id=provider_id,
            duration_seconds=duration_seconds,
            aspect_ratio=aspect_ratio,
            resolution=resolution,
            enable_audio=enable_audio,
            reference_images=reference_images,
            reference_videos=reference_videos,
        )

        trace = JobTrace()
        t0 = time.monotonic()
        try:
            output = await provider.generate(
                prompt,
                config,
                model=model_id,
                duration_seconds=sanitized.duration_seconds,
                aspect_ratio=sanitized.aspect_ratio,
                resolution=sanitized.resolution,
                enable_audio=sanitized.enable_audio,
                reference_images=sanitized.reference_images,
                reference_videos=sanitized.reference_videos,
                extra_params=extra_params,
                trace=trace,
            )
            for video in output.assets:
                validate_video_content(video.data, provider_id, model_id)
        except Exception as exc:
            elapsed_ms = (time.monotonic() - t0) * 1000
            blocked = moderation_block(exc, latency_ms=elapsed_ms)
            if blocked is not None:
                raise blocked from exc
            detail = str(exc) or f"no result within {config.timeout_seconds}s"
            raise VideoGenerationError(
                safe_truncate(
                    f"Video generation failed ({type(exc).__name__}): {detail} "
                    f"[provider={provider_id}, model={model_id}, elapsed={elapsed_ms:.0f}ms]"
                )
                + unresolved_job_note(trace),
                latency_ms=elapsed_ms,
                job_id=trace.unresolved_job_id,
            ) from exc

        elapsed_ms = (time.monotonic() - t0) * 1000
        logger.info(
            "Video generated: provider=%s model=%s elapsed=%.0fms",
            provider_id,
            model_id,
            elapsed_ms,
        )
        return VideoResult(
            videos=output.assets,
            provider=provider_id,
            model=model_id,
            latency_ms=elapsed_ms,
            ignored_overrides=ignored,
            normalizations=normalizations,
            revised_prompt=output.revised_prompt,
            job_id=trace.job_id,
        )

    async def _persist(self, result: VideoResult, prompt: str) -> VideoResult:
        """Store every video through the primary config's media callback and attach the stable references.

        Fail-closed: with a callback configured, a video that cannot be stored (callback error, empty reference) is a
        failed generation. The primary callback stores videos made by any fallback provider too.
        """
        callback = self._config.media_callback
        if callback is None:
            return result
        references: list[str] = []
        try:
            for video in result.videos:
                meta = MediaMeta(prompt=prompt, model=result.model, provider=result.provider)
                reference = await callback(video.data, video.mime_type, meta)
                if not reference:
                    raise ValueError("the media callback returned an empty reference")
                references.append(reference)
        except Exception as exc:
            self._error_count += 1
            raise VideoGenerationError(
                safe_truncate(f"Failed to store the generated video: {exc}"),
                latency_ms=result.latency_ms,
            ) from exc
        return replace(result, persisted_refs=references)
