"""Volcengine (ByteDance Ark) Seedance video generation provider.

Supports Seedance 2.0 / 2.0-mini / 2.0-fast models via the Ark
content generation tasks API. Implements the submit → poll → retrieve → cancel
hooks the job runner drives.

[INPUT]
- toolkits.llms._media_shared.types::ModeCapabilities, ProviderModeCapabilities (POS: Defines the contract between provider capability declarations and the normalization engine.)
- providers._download::fetch_video (POS: SSRF-protected result video download with size cap)
- providers._image_utils.encode_image_data_url (POS: reference image bytes → base64 data URI)

[OUTPUT]
- VolcengineSeedanceProvider: Volcengine Seedance video generation provider.

[POS]
Volcengine Seedance video generation provider. First frame and
reference-image roles follow the Ark multi-image contract (first_frame
plus up to six reference images).
"""

from __future__ import annotations

import logging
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

logger = logging.getLogger(__name__)

_DEFAULT_MODEL = "seedance-2-0"
_DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com"
_DEFAULT_DURATION = 6
_MIN_DURATION = 4
_MAX_DURATION = 15
_MAX_REFERENCE_IMAGES = 7

# Public model ids map to Ark wire model ids.
_MODEL_WIRE_IDS: dict[str, str] = {
    "seedance-2-0": "doubao-seedance-2-0-260128",
    "seedance-2-0-mini": "doubao-seedance-2-0-mini-260615",
    "seedance-2-0-fast": "doubao-seedance-2-0-fast-260128",
}

# Per-model resolution ceiling: mini/fast variants cap at 720p.
_MAX_RESOLUTION_BY_MODEL: dict[str, str] = {
    "seedance-2-0": "1080p",
    "seedance-2-0-mini": "720p",
    "seedance-2-0-fast": "720p",
}

_RESOLUTION_RANK = {"480p": 0, "720p": 1, "1080p": 2}
_ASPECT_RATIO_TO_ARK_RATIO: dict[str, str] = {
    "16:9": "landscape",
    "9:16": "portrait",
    "1:1": "square",
}
_ARK_RATIO_TO_ASPECT_RATIO = {v: k for k, v in _ASPECT_RATIO_TO_ARK_RATIO.items()}

_TERMINAL_FAILED_STATUSES = frozenset({"failed", "cancelled", "expired", "canceled"})


def _clamp_resolution(model: str, resolution: str) -> str:
    """Clamp requested resolution to the model's ceiling (mini/fast cap at 720p)."""
    ceiling = _MAX_RESOLUTION_BY_MODEL.get(model, "1080p")
    if resolution not in _RESOLUTION_RANK or ceiling not in _RESOLUTION_RANK:
        return resolution
    if _RESOLUTION_RANK[resolution] > _RESOLUTION_RANK[ceiling]:
        return ceiling
    return resolution


class VolcengineSeedanceProvider(VideoGenerationProvider):
    """Volcengine Seedance video generation provider (Ark tasks API)."""

    @property
    def provider_id(self) -> str:
        return "volcengine"

    @property
    def display_name(self) -> str:
        return "Volcengine Seedance"

    @property
    def default_model(self) -> str:
        return _DEFAULT_MODEL

    @property
    def supported_models(self) -> tuple[ModelInfo, ...]:
        return (
            ModelInfo(id="seedance-2-0", display_name="Seedance 2.0 (1080p)"),
            ModelInfo(id="seedance-2-0-mini", display_name="Seedance 2.0 Mini (720p)"),
            ModelInfo(id="seedance-2-0-fast", display_name="Seedance 2.0 Fast (720p)"),
        )

    @property
    def capabilities(self) -> ProviderCapabilities:
        _modes = ModeCapabilities(
            supported_aspect_ratios=("16:9", "9:16", "1:1"),
            max_duration_seconds=_MAX_DURATION,
            default_duration=_DEFAULT_DURATION,
        )
        return ProviderCapabilities(
            max_videos=1,
            max_input_images=_MAX_REFERENCE_IMAGES,
            max_input_videos=0,
            max_duration_seconds=_MAX_DURATION,
            supports_aspect_ratio=True,
            supports_resolution=True,
            supports_audio=True,
            supports_watermark=True,
            mode_capabilities=ProviderModeCapabilities(
                generate=_modes,
                image_to_video=_modes,
            ),
        )

    def open_client(self, config: VideoGenerationConfig) -> httpx.AsyncClient:
        api_key = self.require_api_key(config, "Volcengine ARK API key missing")
        return create_httpx_client(
            timeout=httpx.Timeout(config.timeout_seconds, connect=30.0),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        )

    async def submit(self, client: httpx.AsyncClient, request: VideoRequest) -> ProviderJob:
        config = request.config
        effective_model = request.model or config.model or _DEFAULT_MODEL
        if effective_model not in _MODEL_WIRE_IDS:
            raise ValueError(
                f"Unknown Volcengine Seedance model '{effective_model}'. Supported: {', '.join(_MODEL_WIRE_IDS)}"
            )

        body = self._build_body(
            request.prompt,
            wire_model=_MODEL_WIRE_IDS[effective_model],
            duration_seconds=request.duration_seconds,
            aspect_ratio=request.aspect_ratio,
            resolution=request.resolution,
            public_model=effective_model,
            enable_audio=request.enable_audio,
            reference_images=request.reference_images,
            extra_params=request.extra_params,
        )

        resp = await client.post(self._tasks_url(config), json=body)
        resp.raise_for_status()
        task_id = str(resp.json().get("id", "")).strip()
        if not task_id:
            raise ValueError("Volcengine response missing task id")

        if config.progress_callback:
            await config.progress_callback(f"Submitted to Volcengine Seedance (task={task_id}), polling...")
        return ProviderJob(job_id=task_id)

    async def poll(self, client: httpx.AsyncClient, job: ProviderJob, config: VideoGenerationConfig) -> JobStatus:
        resp = await client.get(f"{self._tasks_url(config)}/{job.job_id}", timeout=self.read_timeout(config))
        resp.raise_for_status()
        payload: dict[str, object] = resp.json()
        status = str(payload.get("status", "")).strip().lower()
        if status in ("succeeded", "success"):
            return JobStatus.succeeded(payload)
        if status in _TERMINAL_FAILED_STATUSES:
            error = payload.get("error") or payload.get("last_error") or {}
            message = (
                error.get("message", "") if isinstance(error, dict) else str(error)
            ) or f"Volcengine task {job.job_id} {status}"
            return JobStatus.failed(str(message))
        return JobStatus.running()

    async def retrieve(
        self,
        client: httpx.AsyncClient,
        job: ProviderJob,
        completed: dict[str, object],
        config: VideoGenerationConfig,
    ) -> ProviderOutput:
        return ProviderOutput(assets=await self._download_videos(completed, config))

    async def cancel(self, client: httpx.AsyncClient, job: ProviderJob, config: VideoGenerationConfig) -> bool:
        """Ark cancels only a queued task; the same DELETE removes the record of a finished one, which the runner never sends."""
        resp = await client.delete(f"{self._tasks_url(config)}/{job.job_id}", timeout=self.read_timeout(config))
        logger.info("Volcengine task %s cancel answered HTTP %d", job.job_id, resp.status_code)
        return True

    @staticmethod
    def _tasks_url(config: VideoGenerationConfig) -> str:
        return f"{(config.base_url or _DEFAULT_BASE_URL).rstrip('/')}/api/v3/contents/generations/tasks"

    def _build_body(
        self,
        prompt: str,
        *,
        wire_model: str,
        duration_seconds: int | None,
        aspect_ratio: str | None,
        resolution: str | None,
        public_model: str,
        enable_audio: bool | None,
        reference_images: list[bytes] | None,
        extra_params: dict[str, object] | None,
    ) -> dict[str, object]:
        from ._image_utils import encode_image_data_url

        content: list[dict[str, object]] = [{"type": "text", "text": prompt}]
        if reference_images:
            images = reference_images[:_MAX_REFERENCE_IMAGES]
            for index, image_data in enumerate(images):
                content.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": encode_image_data_url(image_data)},
                        "role": "first_frame" if index == 0 else "reference_image",
                    }
                )

        dur = duration_seconds if duration_seconds is not None else _DEFAULT_DURATION
        body: dict[str, object] = {
            "model": wire_model,
            "content": content,
            "duration": max(_MIN_DURATION, min(_MAX_DURATION, dur)),
        }

        ratio = _ASPECT_RATIO_TO_ARK_RATIO.get(aspect_ratio or "") if aspect_ratio else None
        if ratio:
            body["ratio"] = ratio
        if resolution:
            body["resolution"] = _clamp_resolution(public_model, resolution.lower())
        if enable_audio is not None:
            body["generate_audio"] = enable_audio

        if extra_params:
            watermark = extra_params.get("watermark")
            if isinstance(watermark, bool):
                body["watermark"] = watermark
            seed = extra_params.get("seed")
            if isinstance(seed, int):
                body["seed"] = seed
            camera_fixed = extra_params.get("camera_fixed")
            if isinstance(camera_fixed, bool):
                body["camera_fixed"] = camera_fixed

        return body

    async def _download_videos(
        self,
        payload: dict[str, object],
        config: VideoGenerationConfig,
    ) -> list[VideoAsset]:
        urls: list[str] = []
        content = payload.get("content")
        if isinstance(content, dict):
            video_url = content.get("video_url")
            if isinstance(video_url, str) and video_url.strip():
                urls.append(video_url.strip())
        urls = list(dict.fromkeys(urls))

        if not urls:
            raise ValueError("Volcengine task succeeded without a video URL")

        videos: list[VideoAsset] = []
        for index, url in enumerate(urls):
            resp = await fetch_video(url, config)
            mime = resp.headers.get("content-type", "video/mp4").strip()
            metadata: dict[str, object] = {"source_url": url}
            resolution = payload.get("resolution")
            if isinstance(resolution, str) and resolution.strip():
                ark_ratio = str(payload.get("ratio", "")).strip()
                metadata["resolution"] = resolution.strip()
                if ark_ratio in _ARK_RATIO_TO_ASPECT_RATIO:
                    metadata["aspect_ratio"] = _ARK_RATIO_TO_ASPECT_RATIO[ark_ratio]
            videos.append(
                VideoAsset(
                    data=resp.content,
                    mime_type=mime,
                    filename=f"video-{index + 1}.mp4",
                    metadata=metadata,
                )
            )
        return videos

    async def health_check(self, config: VideoGenerationConfig) -> bool:
        api_key = config.api_key.get_secret_value() if config.api_key else None
        if not api_key:
            return False
        try:
            async with create_httpx_client(
                timeout=httpx.Timeout(20.0),
                headers={"Authorization": f"Bearer {api_key}"},
            ) as client:
                # Zero-cost credential probe: list one task without creating any.
                resp = await client.get(f"{self._tasks_url(config)}?page_size=1")
                return resp.status_code == 200
        except Exception:
            return False
