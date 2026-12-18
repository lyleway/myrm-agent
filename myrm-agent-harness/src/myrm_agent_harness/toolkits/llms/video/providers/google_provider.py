"""Google Veo video generation provider.

Supports Veo 2.0 / 3.0 / 3.1 via the Gemini generateVideos API.
Implements the submit → poll operation → retrieve hooks the job runner drives; no cancel request
is sent for the operation (``cancel`` keeps the base default).

[INPUT]
- toolkits.llms._media_shared.types::ModeCapabilities, ProviderModeCapabilities (POS: Defines the contract between provider capability declarations and the normalization engine.)
- providers._download::fetch_video (POS: SSRF-protected result video download with size cap)

[OUTPUT]
- GoogleVeoProvider: Google Veo video generation provider using REST API.

[POS]
Google Veo video generation provider.
"""

from __future__ import annotations

import base64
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

_DEFAULT_MODEL = "veo-3.1-fast-generate-preview"
_DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com"
_SUPPORTED_DURATIONS = (4, 6, 8)
_ASPECT_RATIO_MAP: dict[str, str] = {
    "16:9": "16:9",
    "9:16": "9:16",
}
_RESOLUTION_MAP: dict[str, str] = {
    "720P": "720p",
    "1080P": "1080p",
}


def _build_image_payload(image_data: bytes) -> dict[str, str]:
    """Build Google Veo image field from raw bytes."""
    from ._image_utils import detect_image_mime, encode_image_base64

    return {
        "bytesBase64Encoded": encode_image_base64(image_data),
        "mimeType": detect_image_mime(image_data),
    }


def _resolve_duration(seconds: int | None) -> int | None:
    if seconds is None:
        return None
    clamped = max(_SUPPORTED_DURATIONS[0], min(_SUPPORTED_DURATIONS[-1], seconds))
    return min(_SUPPORTED_DURATIONS, key=lambda d: abs(d - clamped))


def _resolve_aspect_ratio(aspect_ratio: str | None) -> str | None:
    if not aspect_ratio:
        return None
    return _ASPECT_RATIO_MAP.get(aspect_ratio)


def _resolve_resolution(resolution: str | None) -> str | None:
    if not resolution:
        return None
    return _RESOLUTION_MAP.get(resolution)


class GoogleVeoProvider(VideoGenerationProvider):
    """Google Veo video generation provider using REST API."""

    @property
    def provider_id(self) -> str:
        return "gemini"

    @property
    def display_name(self) -> str:
        return "Google Veo"

    @property
    def default_model(self) -> str:
        return _DEFAULT_MODEL

    @property
    def supported_models(self) -> tuple[ModelInfo, ...]:
        return (
            ModelInfo(id="veo-3.1-fast-generate-preview", display_name="Veo 3.1 Fast"),
            ModelInfo(id="veo-3.0-generate-preview", display_name="Veo 3.0"),
        )

    @property
    def capabilities(self) -> ProviderCapabilities:
        _t2v = ModeCapabilities(
            supported_aspect_ratios=("16:9", "9:16"),
            supported_durations=_SUPPORTED_DURATIONS,
            max_duration_seconds=8,
        )
        return ProviderCapabilities(
            max_videos=1,
            max_input_images=1,
            max_input_videos=1,
            max_duration_seconds=8,
            supported_durations=_SUPPORTED_DURATIONS,
            supports_aspect_ratio=True,
            supports_resolution=True,
            supports_audio=True,
            mode_capabilities=ProviderModeCapabilities(
                generate=_t2v,
                image_to_video=_t2v,
            ),
        )

    def open_client(self, config: VideoGenerationConfig) -> httpx.AsyncClient:
        self.require_api_key(config, "Google API key missing")
        return create_httpx_client(timeout=httpx.Timeout(config.timeout_seconds, connect=30.0))

    async def submit(self, client: httpx.AsyncClient, request: VideoRequest) -> ProviderJob:
        config = request.config
        api_key = self.require_api_key(config, "Google API key missing")
        effective_model = request.model or config.model or _DEFAULT_MODEL

        gen_config: dict[str, object] = {"numberOfVideos": 1}
        dur = _resolve_duration(request.duration_seconds or config.default_duration_seconds)
        if dur is not None:
            gen_config["durationSeconds"] = dur
        ar = _resolve_aspect_ratio(request.aspect_ratio or config.default_aspect_ratio)
        if ar:
            gen_config["aspectRatio"] = ar
        res = _resolve_resolution(request.resolution or config.default_resolution)
        if res:
            gen_config["resolution"] = res
        if request.enable_audio is True:
            gen_config["generateAudio"] = True

        body: dict[str, object] = {
            "model": f"models/{effective_model}",
            "prompt": request.prompt,
            "config": gen_config,
        }
        if request.reference_images:
            body["image"] = _build_image_payload(request.reference_images[0])

        url = f"{self._base_url(config)}/v1beta/models/{effective_model}:generateVideos?key={api_key}"
        resp = await client.post(url, json=body)
        resp.raise_for_status()
        op_name = str(resp.json().get("name", "")).strip()
        if not op_name:
            raise ValueError("Google Veo response missing operation name")

        if config.progress_callback:
            await config.progress_callback("Submitted to Google Veo, polling operation...")
        return ProviderJob(job_id=op_name)

    async def poll(self, client: httpx.AsyncClient, job: ProviderJob, config: VideoGenerationConfig) -> JobStatus:
        resp = await client.get(
            f"{self._base_url(config)}/v1beta/{job.job_id}",
            params={"key": self.require_api_key(config, "Google API key missing")},
            timeout=self.read_timeout(config),
        )
        resp.raise_for_status()
        op: dict[str, object] = resp.json()
        if not op.get("done"):
            return JobStatus.running()
        if op.get("error"):
            return JobStatus.failed(f"Google Veo generation failed: {op['error']}")
        return JobStatus.succeeded(op)

    async def retrieve(
        self,
        client: httpx.AsyncClient,
        job: ProviderJob,
        completed: dict[str, object],
        config: VideoGenerationConfig,
    ) -> ProviderOutput:
        return ProviderOutput(assets=await self._extract_videos(completed, config))

    @staticmethod
    def _base_url(config: VideoGenerationConfig) -> str:
        return (config.base_url or _DEFAULT_BASE_URL).rstrip("/")

    async def _extract_videos(
        self,
        operation: dict[str, object],
        config: VideoGenerationConfig,
    ) -> list[VideoAsset]:
        response = operation.get("response", {})
        if not isinstance(response, dict):
            raise ValueError("Google Veo response missing result data")
        generated = response.get("generatedVideos", [])
        if not generated:
            raise ValueError("Google Veo response has no generated videos")

        videos: list[VideoAsset] = []
        for i, entry in enumerate(generated):
            if not isinstance(entry, dict):
                continue
            video = entry.get("video", {})
            if not isinstance(video, dict):
                continue

            video_bytes_b64 = video.get("videoBytes")
            if video_bytes_b64:
                data = base64.b64decode(video_bytes_b64)
                if len(data) > config.max_download_bytes:
                    raise ValueError("Video exceeds max download size")
                videos.append(
                    VideoAsset(
                        data=data,
                        mime_type="video/mp4",
                        filename=f"video-{i + 1}.mp4",
                    )
                )
            else:
                uri = video.get("uri")
                if uri:
                    resp = await fetch_video(str(uri), config)
                    videos.append(
                        VideoAsset(
                            data=resp.content,
                            mime_type="video/mp4",
                            filename=f"video-{i + 1}.mp4",
                        )
                    )

        if not videos:
            raise ValueError("Google Veo: no downloadable videos in response")
        return videos

    async def health_check(self, config: VideoGenerationConfig) -> bool:
        api_key = config.api_key.get_secret_value() if config.api_key else None
        if not api_key:
            return False
        try:
            async with create_httpx_client(timeout=httpx.Timeout(10.0)) as client:
                resp = await client.get(
                    f"{self._base_url(config)}/v1beta/models",
                    params={"key": api_key},
                )
                return resp.status_code == 200
        except Exception:
            return False
