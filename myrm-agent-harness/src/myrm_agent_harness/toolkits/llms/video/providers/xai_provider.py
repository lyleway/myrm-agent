"""xAI Grok Imagine video generation provider.

Supports T2V, I2V, video extend, and video edit via xAI /v1/videos endpoints.
Implements the submit → poll → retrieve hooks the job runner drives; the job carries the request mode and model.
xAI documents no interface to cancel a video job, so ``cancel`` keeps the base default.

[INPUT]
- toolkits.llms._media_shared.types::ModeCapabilities, ProviderModeCapabilities (POS: Defines the contract between provider capability declarations and the normalization engine.)
- providers._download::fetch_video (POS: SSRF-protected result URL download with size cap)

[OUTPUT]
- XAIGrokProvider: class — xAI Grok video generation provider

[POS]
xAI Grok Imagine video generation provider.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx

from myrm_agent_harness.infra.tls_compat import create_httpx_client
from myrm_agent_harness.toolkits.llms._media_shared.types import (
    ModeCapabilities,
    ProviderModeCapabilities,
)

from ..models import JobStatus, ProviderCapabilities, ProviderJob, VideoAsset
from ._download import fetch_video
from .base import ModelInfo, ProviderOutput, VideoGenerationProvider

if TYPE_CHECKING:
    from ..models import VideoGenerationConfig, VideoRequest

_DEFAULT_MODEL = "grok-imagine-video"
_DEFAULT_BASE_URL = "https://api.x.ai/v1"
_I2V_MODEL = "grok-imagine-video-1.5"
_MAX_DURATION = 15
_SUPPORTED_ASPECT_RATIOS = ("1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3")
_SUPPORTED_RESOLUTIONS = ("480p", "720p")
_MAX_REFERENCE_IMAGES = 7


def _clamp_duration(
    seconds: int | None,
    *,
    has_image_input: bool = False,
) -> int:
    """Clamp requested duration to xAI limits (1–15s, 1–10s with image)."""
    value = seconds if seconds is not None else 8
    value = max(1, min(_MAX_DURATION, value))
    if has_image_input and value > 10:
        value = 10
    return value


def _resolve_aspect_ratio(aspect_ratio: str | None) -> str:
    if aspect_ratio and aspect_ratio in _SUPPORTED_ASPECT_RATIOS:
        return aspect_ratio
    return "16:9"


def _resolve_resolution(resolution: str | None) -> str:
    if not resolution:
        return "720p"
    normalized = resolution.lower().rstrip("p") + "p"
    if normalized in _SUPPORTED_RESOLUTIONS:
        return normalized
    return "720p"


def _build_image_input(image_data: bytes) -> dict[str, str]:
    """Build xAI single-image input from raw image bytes as base64 data URL."""
    from ._image_utils import encode_image_data_url

    return {"url": encode_image_data_url(image_data)}


def _build_reference_images_input(images: list[bytes]) -> list[dict[str, str]]:
    """Build xAI reference_images array for T2V style reference mode."""
    from ._image_utils import encode_image_data_url

    return [{"url": encode_image_data_url(img)} for img in images]


class XAIGrokProvider(VideoGenerationProvider):
    """xAI Grok Imagine video generation provider."""

    @property
    def provider_id(self) -> str:
        return "xai"

    @property
    def display_name(self) -> str:
        return "xAI Grok"

    @property
    def default_model(self) -> str:
        return _DEFAULT_MODEL

    @property
    def supported_models(self) -> tuple[ModelInfo, ...]:
        return (
            ModelInfo(id="grok-imagine-video", display_name="Grok Imagine Video"),
            ModelInfo(id="grok-imagine-video-1.5", display_name="Grok Imagine Video 1.5"),
        )

    @property
    def capabilities(self) -> ProviderCapabilities:
        _t2v = ModeCapabilities(
            supported_aspect_ratios=_SUPPORTED_ASPECT_RATIOS,
            max_duration_seconds=_MAX_DURATION,
        )
        _i2v = ModeCapabilities(
            supported_aspect_ratios=_SUPPORTED_ASPECT_RATIOS,
            max_duration_seconds=10,
        )
        _v2v = ModeCapabilities(
            max_duration_seconds=10,
        )
        return ProviderCapabilities(
            max_videos=1,
            max_input_images=_MAX_REFERENCE_IMAGES,
            max_input_videos=1,
            max_duration_seconds=_MAX_DURATION,
            supports_aspect_ratio=True,
            supports_resolution=True,
            supports_audio=False,
            mode_capabilities=ProviderModeCapabilities(
                generate=_t2v,
                image_to_video=_i2v,
                video_to_video=_v2v,
            ),
        )

    def open_client(self, config: VideoGenerationConfig) -> httpx.AsyncClient:
        api_key = self.require_api_key(config, "xAI API key missing")
        return create_httpx_client(
            timeout=httpx.Timeout(config.timeout_seconds, connect=30.0),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        )

    async def submit(self, client: httpx.AsyncClient, request: VideoRequest) -> ProviderJob:
        config = request.config
        images: list[bytes] = request.reference_images or []
        is_single_image = len(images) == 1
        is_multi_ref = len(images) > 1
        if request.model:
            effective_model = request.model
        elif config.model:
            effective_model = config.model
        elif is_single_image:
            effective_model = _I2V_MODEL
        else:
            effective_model = _DEFAULT_MODEL

        clamped_duration = _clamp_duration(
            request.duration_seconds or config.default_duration_seconds,
            has_image_input=is_single_image,
        )
        resolved_ar = _resolve_aspect_ratio(request.aspect_ratio or config.default_aspect_ratio)
        resolved_res = _resolve_resolution(request.resolution or config.default_resolution)

        video_source_url = self._extract_video_source_url(request.extra_params)
        mode = self._resolve_mode(request.reference_videos, video_source_url, request.duration_seconds)

        body: dict[str, object] = {"model": effective_model, "prompt": request.prompt}
        if mode == "extend":
            body["video"] = {"url": video_source_url}
            body["duration"] = min(10, max(2, clamped_duration))
            endpoint = "/videos/extensions"
        elif mode == "edit":
            body["video"] = {"url": video_source_url}
            endpoint = "/videos/edits"
        else:
            body["duration"] = clamped_duration
            body["aspect_ratio"] = resolved_ar
            body["resolution"] = resolved_res
            if is_single_image:
                body["image"] = _build_image_input(images[0])
            elif is_multi_ref:
                body["reference_images"] = _build_reference_images_input(images)
            endpoint = "/videos/generations"

        resp = await client.post(
            f"{self._base_url(config)}{endpoint}",
            json=body,
            headers={"x-idempotency-key": request.idempotency_key},
        )
        resp.raise_for_status()
        request_id = str(resp.json().get("request_id", "")).strip()
        if not request_id:
            raise ValueError("xAI response missing request_id")

        if config.progress_callback:
            await config.progress_callback(f"Submitted to xAI {mode} (id={request_id}), polling...")
        return ProviderJob(
            job_id=request_id,
            context={"mode": mode, "model": effective_model, "duration": str(clamped_duration)},
        )

    async def poll(self, client: httpx.AsyncClient, job: ProviderJob, config: VideoGenerationConfig) -> JobStatus:
        resp = await client.get(f"{self._base_url(config)}/videos/{job.job_id}", timeout=self.read_timeout(config))
        resp.raise_for_status()
        payload: dict[str, object] = resp.json()
        status = str(payload.get("status", "")).lower().strip()
        if status == "done":
            return JobStatus.succeeded(payload)
        if status in ("failed", "error", "expired", "cancelled"):
            err_obj = payload.get("error")
            err_msg = str(err_obj.get("message", "")) if isinstance(err_obj, dict) else ""
            return JobStatus.failed(err_msg or f"xAI video generation {status}")
        return JobStatus.running()

    async def retrieve(
        self,
        client: httpx.AsyncClient,
        job: ProviderJob,
        completed: dict[str, object],
        config: VideoGenerationConfig,
    ) -> ProviderOutput:
        video_data = completed.get("video", {})
        if not isinstance(video_data, dict):
            video_data = {}
        video_url = str(video_data.get("url", "")).strip()
        if not video_url:
            raise ValueError("xAI video response missing video URL")

        response = await fetch_video(video_url, config)
        video_meta: dict[str, object] = {
            "request_id": job.job_id,
            "model": completed.get("model", job.context["model"]),
            "duration": video_data.get("duration", int(job.context["duration"])),
            "mode": job.context["mode"],
            "video_url": video_url,
        }
        asset = VideoAsset(
            data=response.content,
            mime_type="video/mp4",
            filename=f"video-xai-{job.job_id[:8]}.mp4",
            metadata=video_meta,
        )
        return ProviderOutput(assets=[asset])

    @staticmethod
    def _base_url(config: VideoGenerationConfig) -> str:
        return (config.base_url or _DEFAULT_BASE_URL).rstrip("/")

    @staticmethod
    def _extract_video_source_url(extra_params: dict[str, object] | None) -> str | None:
        """Extract first public video URL from extra_params (set by video_engine)."""
        if not extra_params:
            return None
        urls = extra_params.get("_video_source_urls")
        if isinstance(urls, list) and urls:
            url = str(urls[0]).strip()
            if url.startswith(("http://", "https://")):
                return url
        return None

    @staticmethod
    def _resolve_mode(
        reference_videos: list[bytes] | None,
        video_source_url: str | None,
        duration_seconds: int | None,
    ) -> str:
        """Determine xAI operation mode: generate, extend, or edit."""
        if not reference_videos or not video_source_url:
            return "generate"
        if duration_seconds is not None:
            return "extend"
        return "edit"

    async def health_check(self, config: VideoGenerationConfig) -> bool:
        api_key = config.api_key.get_secret_value() if config.api_key else None
        if not api_key:
            return False
        try:
            async with create_httpx_client(
                timeout=httpx.Timeout(10.0),
                headers={"Authorization": f"Bearer {api_key}"},
            ) as client:
                resp = await client.get(f"{self._base_url(config)}/models")
                return resp.status_code == 200
        except Exception:
            return False
