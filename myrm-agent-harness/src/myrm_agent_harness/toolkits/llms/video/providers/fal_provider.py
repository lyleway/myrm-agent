"""FAL.ai video generation provider (Black Forest Labs FLUX.3 Video, Kling, Luma).

Supports T2V, I2V, Keyframes-to-Video interpolation, and Video Continuation
via FAL.ai unified queue and submission API endpoints. Implements the submit → poll → retrieve → cancel
hooks the job runner drives.

[INPUT]
- toolkits.llms._media_shared.types::ModeCapabilities, ProviderModeCapabilities (POS: Defines the contract between provider capability declarations and the normalization engine.)
- providers._download::fetch_video (SSRF-protected video asset downloads)

[OUTPUT]
- FalVideoProvider: class — FAL.ai Video Provider

[POS]
FAL.ai video generation provider supporting FLUX.3 Video, Keyframes, and Continuation.
"""

from __future__ import annotations

import base64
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

_DEFAULT_MODEL = "fal-ai/flux-3-video"
_DEFAULT_BASE_URL = "https://queue.fal.run"
_QUEUE_TIMEOUT_SECONDS = 30.0
_SUPPORTED_DURATIONS = (5, 10)
_ASPECT_RATIO_MAP: dict[str, str] = {
    "16:9": "16:9",
    "9:16": "9:16",
    "1:1": "1:1",
    "4:3": "4:3",
    "3:4": "3:4",
}


def _encode_data_uri(image_bytes: bytes, mime_type: str = "image/png") -> str:
    """Encode image bytes into data URI scheme for FAL API."""
    encoded = base64.b64encode(image_bytes).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


class FalVideoProvider(VideoGenerationProvider):
    """FAL.ai video generation provider with Keyframes and Continuation support."""

    @property
    def provider_id(self) -> str:
        return "fal"

    @property
    def display_name(self) -> str:
        return "FAL.ai (FLUX.3 Video & Kling)"

    @property
    def default_model(self) -> str:
        return _DEFAULT_MODEL

    @property
    def supported_models(self) -> tuple[ModelInfo, ...]:
        return (
            ModelInfo(id="fal-ai/flux-3-video", display_name="BFL FLUX.3 Video"),
            ModelInfo(
                id="fal-ai/kling-video/v1.6/pro",
                display_name="Kling 1.6 Pro (Keyframes/Continuation)",
            ),
            ModelInfo(id="fal-ai/luma-dream-machine", display_name="Luma Dream Machine"),
        )

    @property
    def capabilities(self) -> ProviderCapabilities:
        t2v = ModeCapabilities(
            supported_aspect_ratios=tuple(_ASPECT_RATIO_MAP.keys()),
            supported_durations=_SUPPORTED_DURATIONS,
        )
        i2v = ModeCapabilities(
            supported_aspect_ratios=tuple(_ASPECT_RATIO_MAP.keys()),
            supported_durations=_SUPPORTED_DURATIONS,
        )
        v2v = ModeCapabilities(
            supported_aspect_ratios=tuple(_ASPECT_RATIO_MAP.keys()),
            supported_durations=_SUPPORTED_DURATIONS,
        )
        return ProviderCapabilities(
            max_videos=1,
            max_input_images=4,
            max_input_videos=1,
            max_duration_seconds=10,
            supported_durations=_SUPPORTED_DURATIONS,
            supports_aspect_ratio=True,
            supports_audio=True,
            mode_capabilities=ProviderModeCapabilities(
                generate=t2v,
                image_to_video=i2v,
                video_to_video=v2v,
            ),
        )

    def open_client(self, config: VideoGenerationConfig) -> httpx.AsyncClient:
        api_key = self.require_api_key(config, "FAL.ai API key is required")
        return create_httpx_client(
            timeout=_QUEUE_TIMEOUT_SECONDS,
            headers={"Authorization": f"Key {api_key}", "Content-Type": "application/json"},
        )

    async def submit(self, client: httpx.AsyncClient, request: VideoRequest) -> ProviderJob:
        """Send the request to the FAL queue; its answer names the status, result and cancel URLs of the queued request."""
        config = request.config
        selected_model = request.model or self.default_model
        base_url = (config.base_url or _DEFAULT_BASE_URL).rstrip("/")
        submit_url = f"{base_url}/{selected_model}"

        logger.info("Submitting video generation to FAL queue model=%s", selected_model)
        resp = await client.post(submit_url, json=self._build_payload(request))
        if resp.status_code not in (200, 201, 202):
            raise httpx.HTTPStatusError(
                f"FAL submission failed ({resp.status_code}): {resp.text}",
                request=httpx.Request("POST", submit_url),
                response=resp,
            )

        submit_data = resp.json()
        request_id = str(submit_data.get("request_id") or "")
        # Queue URLs address the app (owner/app), not the full model path.
        app_url = f"{base_url}/{'/'.join(selected_model.split('/')[:2])}/requests/{request_id}"
        context = {"model": selected_model}
        if submit_data.get("status_url") or request_id:
            context["status_url"] = str(submit_data.get("status_url") or f"{app_url}/status")
            context["response_url"] = str(submit_data.get("response_url") or app_url)
            context["cancel_url"] = str(submit_data.get("cancel_url") or f"{app_url}/cancel")
            return ProviderJob(job_id=request_id, context=context)

        # Direct synchronous response: the video is already in the answer.
        video_info = submit_data.get("video") or submit_data
        video_url = video_info.get("url") if isinstance(video_info, dict) else None
        if not video_url:
            raise RuntimeError(f"FAL returned unrecognized response: {submit_data}")
        context["result_video_url"] = str(video_url)
        return ProviderJob(job_id=request_id, context=context)

    async def poll(self, client: httpx.AsyncClient, job: ProviderJob, config: VideoGenerationConfig) -> JobStatus:
        if job.context.get("result_video_url"):
            return JobStatus.succeeded({})

        resp = await client.get(job.context["status_url"], timeout=self.read_timeout(config))
        resp.raise_for_status()
        status_info: dict[str, object] = resp.json()
        status_str = status_info.get("status")
        if status_str == "COMPLETED":
            return JobStatus.succeeded(status_info)
        if status_str in ("FAILED", "ERROR"):
            return JobStatus.failed(f"FAL video generation failed: {status_info.get('error', 'unknown error')}")
        return JobStatus.running()

    async def retrieve(
        self,
        client: httpx.AsyncClient,
        job: ProviderJob,
        completed: dict[str, object],
        config: VideoGenerationConfig,
    ) -> ProviderOutput:
        video_url = job.context.get("result_video_url")
        if not video_url:
            # The status answer only says the request completed; the video is in the result it points to.
            resp = await client.get(
                job.context.get("response_url") or job.context["status_url"],
                timeout=self.read_timeout(config),
            )
            resp.raise_for_status()
            result: dict[str, object] = resp.json()
            video_entry = result.get("video")
            video_url = video_entry.get("url") if isinstance(video_entry, dict) else None
            if not video_url:
                raise RuntimeError(f"FAL result missing video url: {result}")

        response = await fetch_video(str(video_url), config)
        metadata: dict[str, object] = {"model": job.context["model"]}
        if job.job_id:
            metadata["request_id"] = job.job_id
        return ProviderOutput(
            assets=[VideoAsset(data=response.content, mime_type="video/mp4")],
            provider_metadata=metadata,
        )

    async def cancel(self, client: httpx.AsyncClient, job: ProviderJob, config: VideoGenerationConfig) -> bool:
        """FAL removes a queued request (HTTP 200) or asks a running one to stop (HTTP 202); a finished one answers 400."""
        cancel_url = job.context.get("cancel_url")
        if not cancel_url:
            return False
        resp = await client.put(cancel_url, timeout=self.read_timeout(config))
        logger.info("FAL request %s cancel answered HTTP %d", job.job_id, resp.status_code)
        return True

    @staticmethod
    def _build_payload(request: VideoRequest) -> dict[str, object]:
        extra_params = request.extra_params
        reference_images = request.reference_images
        reference_videos = request.reference_videos

        payload: dict[str, object] = {"prompt": request.prompt}
        if request.duration_seconds:
            payload["duration"] = request.duration_seconds
        if request.aspect_ratio and request.aspect_ratio in _ASPECT_RATIO_MAP:
            payload["aspect_ratio"] = _ASPECT_RATIO_MAP[request.aspect_ratio]
        if request.enable_audio is not None:
            payload["enable_audio"] = request.enable_audio

        # Explicit generation mode handling: "auto", "t2v", "i2v", "keyframes", "continuation"
        generation_mode = "auto"
        if extra_params and "generation_mode" in extra_params:
            generation_mode = str(extra_params["generation_mode"]).lower()

        # Keyframes or single reference image support
        if reference_images:
            payload["image_url"] = _encode_data_uri(reference_images[0])
            if generation_mode == "keyframes" or (generation_mode == "auto" and len(reference_images) >= 2):
                payload["end_image_url"] = _encode_data_uri(reference_images[-1])
                payload["mode"] = "keyframes"

        # 1. Prefer parent_request_id for zero-bandwidth cloud continuation
        parent_request_id: str | None = None
        if extra_params:
            for key in ("parent_request_id", "parent_id", "request_id_continuation"):
                val = extra_params.get(key)
                if isinstance(val, str) and val.strip():
                    parent_request_id = val.strip()
                    break

        if parent_request_id:
            payload["parent_request_id"] = parent_request_id
            payload["continuation"] = True

        # 2. Check for remote video source URL
        remote_video_url: str | None = None
        if not parent_request_id and extra_params:
            if isinstance(extra_params.get("video_url"), str):
                remote_video_url = str(extra_params["video_url"])
            else:
                raw_urls = extra_params.get("_video_source_urls")
                if isinstance(raw_urls, list):
                    source_urls = [u for u in raw_urls if isinstance(u, str)]
                    if source_urls:
                        remote_video_url = source_urls[0]

        if remote_video_url:
            # Optimal path: pass URL directly to avoid 413 Payload Too Large
            payload["video_url"] = remote_video_url
            payload["continuation"] = True
        elif not parent_request_id and reference_videos:
            # Check if reference_videos[0] is utf-8 encoded HTTP(S) URL
            first_ref = reference_videos[0]
            if first_ref.startswith((b"http://", b"https://")):
                payload["video_url"] = first_ref.decode("utf-8")
                payload["continuation"] = True
            else:
                # Fallback path for raw bytes input with 5MB payload protection
                max_inline_video_bytes = 5 * 1024 * 1024
                if len(first_ref) > max_inline_video_bytes:
                    raise ValueError(
                        f"Reference video exceeds {max_inline_video_bytes} bytes limit "
                        f"({len(first_ref)} bytes) for inline transfer. "
                        "Use parent_request_id or provide a remote video_url to prevent HTTP 413."
                    )
                encoded_video = base64.b64encode(first_ref).decode("ascii")
                payload["video_url"] = f"data:video/mp4;base64,{encoded_video}"
                payload["continuation"] = True

        if extra_params:
            for k, v in extra_params.items():
                if k.startswith("_"):
                    continue
                if v is not None:
                    # Explicit extra_params overrides implicit guesses
                    payload[k] = v
        return payload

    async def health_check(self, config: VideoGenerationConfig) -> bool:
        """Probe FAL API connectivity using user API key."""
        api_key = config.api_key.get_secret_value() if config.api_key else ""
        if not api_key:
            return False

        base_url = (config.base_url or _DEFAULT_BASE_URL).rstrip("/")
        # Verify connectivity by checking queue status endpoint
        probe_url = f"{base_url}/fal-ai/flux-3-video"
        client = create_httpx_client(timeout=10.0)
        try:
            # Send OPTIONS or lightweight GET
            headers = {"Authorization": f"Key {api_key}"}
            resp = await client.get(probe_url, headers=headers)
            # 400 or 405 means endpoint exists and reached, 401/403 means auth failure
            return resp.status_code in (200, 400, 405)
        except Exception as e:
            logger.warning("FAL health check failed: %s", e)
            return False
        finally:
            await client.aclose()
