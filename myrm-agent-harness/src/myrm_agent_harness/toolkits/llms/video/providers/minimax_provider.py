"""MiniMax Hailuo video generation provider.

Supports Hailuo 2.3 / 02 / I2V models via the MiniMax API.
Implements the submit → poll → retrieve hooks the job runner drives; the result is a direct URL or a file_id.
MiniMax documents no interface to cancel a video job, so ``cancel`` keeps the base default.

[INPUT]
- toolkits.llms._media_shared.types::ModeCapabilities, ProviderModeCapabilities (POS: Defines the contract between provider capability declarations and the normalization engine.)
- toolkits.llms._media_shared.upstream_failures::UpstreamRefusedError (POS: marks a refusal the provider states inside an HTTP 200 answer)
- providers._download::fetch_video (POS: SSRF-protected result video download with size cap)

[OUTPUT]
- MiniMaxVideoProvider: MiniMax Hailuo video generation provider.

[POS]
MiniMax Hailuo video generation provider.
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
from myrm_agent_harness.toolkits.llms._media_shared.upstream_failures import UpstreamRefusedError

from ..models import JobStatus, ProviderCapabilities, ProviderJob, VideoAsset
from ._download import fetch_video
from .base import ModelInfo, ProviderOutput, VideoGenerationProvider

if TYPE_CHECKING:
    from ..models import VideoGenerationConfig, VideoRequest

_DEFAULT_MODEL = "MiniMax-Hailuo-2.3"
_DEFAULT_BASE_URL = "https://api.minimax.io"
_MODEL_DURATIONS: dict[str, tuple[int, ...]] = {
    "MiniMax-Hailuo-2.3": (6, 10),
    "MiniMax-Hailuo-02": (6, 10),
}


def _resolve_duration(model: str, seconds: int | None) -> int | None:
    if seconds is None:
        return None
    rounded = max(1, seconds)
    allowed = _MODEL_DURATIONS.get(model)
    if not allowed:
        return rounded
    return min(allowed, key=lambda d: abs(d - rounded))


def _assert_base_resp(base_resp: dict[str, object] | None, context: str) -> None:
    if not base_resp or not isinstance(base_resp, dict):
        return
    code = base_resp.get("status_code")
    if isinstance(code, int) and code != 0:
        msg = base_resp.get("status_msg", "unknown error")
        raise UpstreamRefusedError(f"{context} ({code}): {msg}")


class MiniMaxVideoProvider(VideoGenerationProvider):
    """MiniMax Hailuo video generation provider."""

    @property
    def provider_id(self) -> str:
        return "minimax"

    @property
    def display_name(self) -> str:
        return "MiniMax Hailuo"

    @property
    def default_model(self) -> str:
        return _DEFAULT_MODEL

    @property
    def supported_models(self) -> tuple[ModelInfo, ...]:
        return (
            ModelInfo(id="MiniMax-Hailuo-2.3", display_name="Hailuo 2.3"),
            ModelInfo(id="MiniMax-Hailuo-2.0", display_name="Hailuo 2.0"),
        )

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            max_videos=1,
            max_input_images=1,
            max_input_videos=1,
            max_duration_seconds=10,
            supported_durations_by_model=_MODEL_DURATIONS,
            supports_resolution=True,
            mode_capabilities=ProviderModeCapabilities(
                generate=ModeCapabilities(
                    supported_durations=(6, 10),
                    max_duration_seconds=10,
                ),
                image_to_video=ModeCapabilities(
                    supported_durations=(6, 10),
                    max_duration_seconds=10,
                ),
                video_to_video=ModeCapabilities(
                    supported_durations=(6, 10),
                    max_duration_seconds=10,
                ),
            ),
        )

    def open_client(self, config: VideoGenerationConfig) -> httpx.AsyncClient:
        api_key = self.require_api_key(config, "MiniMax API key missing")
        return create_httpx_client(
            timeout=httpx.Timeout(config.timeout_seconds, connect=30.0),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        )

    async def submit(self, client: httpx.AsyncClient, request: VideoRequest) -> ProviderJob:
        config = request.config
        effective_model = request.model or config.model or _DEFAULT_MODEL

        body: dict[str, object] = {
            "model": effective_model,
            "prompt": request.prompt,
        }
        dur = _resolve_duration(
            effective_model,
            request.duration_seconds or config.default_duration_seconds,
        )
        if dur is not None:
            body["duration"] = dur
        effective_resolution = request.resolution or config.default_resolution
        if effective_resolution:
            body["resolution"] = effective_resolution

        if request.reference_videos:
            body["first_frame_video"] = base64.b64encode(request.reference_videos[0]).decode()
        elif request.reference_images:
            from ._image_utils import encode_image_data_url

            body["first_frame_image"] = encode_image_data_url(request.reference_images[0])

        resp = await client.post(f"{self._base_url(config)}/v1/video_generation", json=body)
        resp.raise_for_status()
        submitted = resp.json()
        _assert_base_resp(submitted.get("base_resp"), "MiniMax video generation failed")
        task_id = (submitted.get("task_id") or "").strip()
        if not task_id:
            raise ValueError("MiniMax response missing task_id")

        if config.progress_callback:
            await config.progress_callback(f"Submitted to MiniMax (task={task_id}), polling...")
        return ProviderJob(job_id=task_id)

    async def poll(self, client: httpx.AsyncClient, job: ProviderJob, config: VideoGenerationConfig) -> JobStatus:
        resp = await client.get(
            f"{self._base_url(config)}/v1/query/video_generation",
            params={"task_id": job.job_id},
            timeout=self.read_timeout(config),
        )
        resp.raise_for_status()
        payload: dict[str, object] = resp.json()
        base_resp_obj = payload.get("base_resp")
        base_resp: dict[str, object] | None = base_resp_obj if isinstance(base_resp_obj, dict) else None
        _assert_base_resp(base_resp, "MiniMax video generation failed")
        raw_status = payload.get("status")
        status = raw_status.strip() if isinstance(raw_status, str) else ""
        if status == "Success":
            return JobStatus.succeeded(payload)
        if status == "Fail":
            msg = (base_resp or {}).get("status_msg") or "MiniMax video generation failed"
            return JobStatus.failed(str(msg))
        return JobStatus.running()

    async def retrieve(
        self,
        client: httpx.AsyncClient,
        job: ProviderJob,
        completed: dict[str, object],
        config: VideoGenerationConfig,
    ) -> ProviderOutput:
        video_url = completed.get("video_url")
        file_id = completed.get("file_id")

        if isinstance(video_url, str) and video_url.strip():
            return ProviderOutput(assets=[await self._download_from_url(video_url.strip(), config)])

        if isinstance(file_id, str) and file_id.strip():
            return ProviderOutput(assets=[await self._download_from_file_id(client, file_id.strip(), config)])

        raise ValueError("MiniMax completed without video URL or file_id")

    @staticmethod
    def _base_url(config: VideoGenerationConfig) -> str:
        return (config.base_url or _DEFAULT_BASE_URL).rstrip("/")

    async def _download_from_url(self, url: str, config: VideoGenerationConfig) -> VideoAsset:
        resp = await fetch_video(url, config)
        mime = resp.headers.get("content-type", "video/mp4").strip()
        ext = "webm" if "webm" in mime else "mp4"
        return VideoAsset(data=resp.content, mime_type=mime, filename=f"video-1.{ext}")

    async def _download_from_file_id(
        self,
        client: httpx.AsyncClient,
        file_id: str,
        config: VideoGenerationConfig,
    ) -> VideoAsset:
        resp = await client.get(
            f"{self._base_url(config)}/v1/files/retrieve",
            params={"file_id": file_id},
            timeout=self.read_timeout(config),
        )
        resp.raise_for_status()
        metadata = resp.json()
        _assert_base_resp(metadata.get("base_resp"), "MiniMax file metadata failed")
        dl_url = (metadata.get("file", {}).get("download_url") or "").strip()
        if not dl_url:
            raise ValueError("MiniMax file metadata missing download_url")
        return await self._download_from_url(dl_url, config)

    async def health_check(self, config: VideoGenerationConfig) -> bool:
        api_key = config.api_key.get_secret_value() if config.api_key else None
        if not api_key:
            return False
        try:
            async with create_httpx_client(
                timeout=httpx.Timeout(10.0),
                headers={"Authorization": f"Bearer {api_key}"},
            ) as client:
                resp = await client.get(f"{self._base_url(config)}/v1/files/list")
                return resp.status_code == 200
        except Exception:
            return False
