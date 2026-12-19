"""Google Gemini Omni video generation provider.

Gemini Omni Flash writes the whole video inside one Interactions API call: ``POST /v1beta/interactions`` answers once
the video is finished and names the Files API file that holds it. The adapter maps that to the job runner's hooks:
``submit`` is the call itself, ``poll`` waits until the Files API reports the file ACTIVE and ``retrieve`` downloads
it. Google documents a cancel only for background interactions, which this adapter does not use, so ``cancel`` keeps
the base default.

The API key travels in the ``x-goog-api-key`` header and only to the configured Google host: the answer's video address
is read for the file's name and never fetched, so a response cannot name another host to send the key to.

One call can take minutes: Google's own samples allow 600 s per request and recommend 900 s and more for 15 s 4K clips.
A deadline that ends the call earlier throws away a video that is already being generated, so the run deadline never
drops below 900 s (``MIN_RUN_DEADLINE_SECONDS``); a config can only raise it. Omni's own latency has not been measured,
so the floor is Google's guidance.

[INPUT]
- toolkits.llms._media_shared.types::ModeCapabilities, ProviderModeCapabilities (POS: Defines the contract between provider capability declarations and the normalization engine.)
- toolkits.llms._media_shared.upstream_failures::UpstreamRefusedError (POS: a refusal inside a successful answer is never sent again)
- providers._download::fetch_video (POS: SSRF-protected result download with size cap that carries the header the provider's host needs)

[OUTPUT]
- GoogleOmniProvider: Google Gemini Omni video generation provider using the Interactions REST API.

[POS]
Google Gemini Omni video generation provider.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, ClassVar
from urllib.parse import urlsplit

import httpx

from myrm_agent_harness.infra.tls_compat import create_httpx_client
from myrm_agent_harness.toolkits.llms._media_shared.types import (
    ModeCapabilities,
    ProviderModeCapabilities,
)
from myrm_agent_harness.toolkits.llms._media_shared.upstream_failures import UpstreamRefusedError

from ..models import JobStatus, ProviderCapabilities, ProviderJob, VideoAsset
from ._download import fetch_video
from ._image_utils import detect_image_mime, encode_image_base64
from .base import ModelInfo, ProviderOutput, VideoGenerationProvider

if TYPE_CHECKING:
    from ..models import VideoGenerationConfig, VideoRequest

_DEFAULT_MODEL = "gemini-omni-1.2-flash"
_DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com"
_API_VERSION = "v1beta"
_API_KEY_HEADER = "x-goog-api-key"
_DEFAULT_VIDEO_MIME = "video/mp4"

_MIN_DURATION_SECONDS = 3
_MAX_DURATION_SECONDS = 15
_SUPPORTED_DURATIONS = tuple(range(_MIN_DURATION_SECONDS, _MAX_DURATION_SECONDS + 1))
_SUPPORTED_ASPECT_RATIOS = ("16:9", "9:16")
_SUPPORTED_RESOLUTIONS = frozenset({"360p", "720p", "1080p", "4k"})
_MAX_REFERENCE_IMAGES = 6

# An interaction that ended without a video; the answer says why in ``errors`` or as text of the model's output.
_ENDED_WITHOUT_VIDEO = frozenset({"failed", "cancelled", "incomplete"})
_DETAIL_MAX_CHARS = 300
# A generated file's name: lowercase letters, digits and dashes, 40 characters at most, no dash at either end.
_FILE_NAME = re.compile(r"(?:^|/)files/([a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?)(?=[:/]|$)")


def _resolve_duration(seconds: int | None) -> str | None:
    """The ``response_format`` duration (whole seconds with an ``s`` suffix), clamped to the 3 to 15 second range."""
    if seconds is None:
        return None
    return f"{max(_MIN_DURATION_SECONDS, min(_MAX_DURATION_SECONDS, seconds))}s"


def _resolve_aspect_ratio(aspect_ratio: str | None) -> str | None:
    return aspect_ratio if aspect_ratio in _SUPPORTED_ASPECT_RATIOS else None


def _resolve_resolution(resolution: str | None) -> str | None:
    normalized = resolution.strip().lower() if resolution else None
    return normalized if normalized in _SUPPORTED_RESOLUTIONS else None


def _image_block(image: bytes) -> dict[str, str]:
    return {"type": "image", "data": encode_image_base64(image), "mime_type": detect_image_mime(image)}


def _interaction_body(request: VideoRequest, model: str) -> dict[str, object]:
    """The body of ``interactions.create``: reference images first, then the prompt, answered as a Files API address.

    ``delivery="uri"`` keeps the answer small (an inline video is limited to 4 MB) and makes the download a separate,
    repeatable request. The prompt alone says how the images are used: Google asks for no ``task`` parameter.
    """
    config = request.config
    content: list[dict[str, str]] = [_image_block(image) for image in (request.reference_images or [])]
    content.append({"type": "text", "text": request.prompt})

    response_format: dict[str, str] = {"type": "video", "delivery": "uri"}
    fields = {
        "duration": _resolve_duration(request.duration_seconds or config.default_duration_seconds),
        "aspect_ratio": _resolve_aspect_ratio(request.aspect_ratio or config.default_aspect_ratio),
        "resolution": _resolve_resolution(request.resolution or config.default_resolution),
    }
    response_format.update({name: value for name, value in fields.items() if value is not None})
    return {"model": model, "input": content, "response_format": response_format}


def _objects(value: object) -> list[dict[str, object]]:
    """The JSON objects among the items of ``value``; empty when it is not a list."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _json_object(response: httpx.Response) -> dict[str, object]:
    body: object = response.json()
    if not isinstance(body, dict):
        raise ValueError("Gemini API answered with something other than a JSON object")
    return body


def _error_reason(response: httpx.Response) -> str:
    """The reason Google gives for a refused call, read from its error body; the status phrase when it gives none."""
    try:
        body: object = response.json()
    except ValueError:
        return response.reason_phrase
    error = body.get("error") if isinstance(body, dict) else None
    message = error.get("message") if isinstance(error, dict) else error
    reason = message.strip() if isinstance(message, str) else ""
    return (reason or response.reason_phrase)[:_DETAIL_MAX_CHARS]


def _raise_for_status(response: httpx.Response) -> None:
    """``raise_for_status`` whose message carries Google's reason: a refused key, quota or argument is named in the body."""
    if response.status_code >= 400:
        raise httpx.HTTPStatusError(
            f"Gemini API answered HTTP {response.status_code}: {_error_reason(response)}",
            request=response.request,
            response=response,
        )


def _interaction_notes(interaction: dict[str, object]) -> str:
    """What a finished interaction says about its outcome: its errors and the text the model wrote instead of a video."""
    notes = [str(error["message"]) for error in _objects(interaction.get("errors")) if error.get("message")]
    for step in _objects(interaction.get("steps")):
        if step.get("type") == "model_output":
            notes.extend(str(block["text"]) for block in _objects(step.get("content")) if block.get("text"))
    text = " ".join(notes).strip()
    return f": {text[:_DETAIL_MAX_CHARS]}" if text else ""


def _video_block(interaction: dict[str, object]) -> dict[str, object]:
    """The video of a completed interaction; an interaction that is not completed or holds none raises."""
    status = interaction.get("status")
    if status == "completed":
        for step in _objects(interaction.get("steps")):
            if step.get("type") != "model_output":
                continue
            for block in _objects(step.get("content")):
                if block.get("type") == "video":
                    return block
        raise UpstreamRefusedError(f"Gemini Omni finished without a video{_interaction_notes(interaction)}")
    if status in _ENDED_WITHOUT_VIDEO:
        raise UpstreamRefusedError(
            f"Gemini Omni did not produce a video (status {status}){_interaction_notes(interaction)}"
        )
    raise RuntimeError(
        f"Gemini Omni interaction {interaction.get('id', '')} answered with status {status!r} instead of a finished "
        "video; it may still complete and be billed"
    )


def _generated_file(video: dict[str, object], interaction_id: str) -> str:
    """The Files API name (``files/<id>``) of the generated video, read from the address the answer gives for it."""
    uri = video.get("uri")
    match = _FILE_NAME.search(urlsplit(uri).path) if isinstance(uri, str) else None
    if match is None:
        raise ValueError(f"Gemini Omni interaction {interaction_id} finished without a downloadable video file")
    return f"files/{match.group(1)}"


class GoogleOmniProvider(VideoGenerationProvider):
    """Google Gemini Omni video generation provider using the Interactions REST API."""

    # Google recommends 900 s and more for its heaviest clips (15 s at 4K); the one call answers only when done.
    MIN_RUN_DEADLINE_SECONDS: ClassVar[int] = 900

    @property
    def provider_id(self) -> str:
        return "gemini"

    @property
    def display_name(self) -> str:
        return "Google Gemini Omni"

    @property
    def default_model(self) -> str:
        return _DEFAULT_MODEL

    @property
    def supported_models(self) -> tuple[ModelInfo, ...]:
        return (ModelInfo(id=_DEFAULT_MODEL, display_name="Gemini Omni 1.2 Flash"),)

    @property
    def capabilities(self) -> ProviderCapabilities:
        mode = ModeCapabilities(
            supported_aspect_ratios=_SUPPORTED_ASPECT_RATIOS,
            supported_durations=_SUPPORTED_DURATIONS,
            max_duration_seconds=_MAX_DURATION_SECONDS,
        )
        return ProviderCapabilities(
            max_videos=1,
            max_input_images=_MAX_REFERENCE_IMAGES,
            max_duration_seconds=_MAX_DURATION_SECONDS,
            supported_durations=_SUPPORTED_DURATIONS,
            supports_aspect_ratio=True,
            supports_resolution=True,
            mode_capabilities=ProviderModeCapabilities(generate=mode, image_to_video=mode),
        )

    def open_client(self, config: VideoGenerationConfig) -> httpx.AsyncClient:
        api_key = self.require_api_key(config, "Google API key missing")
        return create_httpx_client(
            timeout=httpx.Timeout(self.run_deadline_seconds(config), connect=30.0),
            headers={_API_KEY_HEADER: api_key},
        )

    async def submit(self, client: httpx.AsyncClient, request: VideoRequest) -> ProviderJob:
        """Send the generation call; it answers when the video is finished, so the job it returns is already done."""
        config = request.config
        model = request.model or config.model or _DEFAULT_MODEL
        response = await client.post(f"{self._api_root(config)}/interactions", json=_interaction_body(request, model))
        _raise_for_status(response)
        interaction = _json_object(response)
        interaction_id = str(interaction.get("id") or "")
        file_name = _generated_file(_video_block(interaction), interaction_id)
        return ProviderJob(job_id=interaction_id, context={"file": file_name, "model": model})

    async def poll(self, client: httpx.AsyncClient, job: ProviderJob, config: VideoGenerationConfig) -> JobStatus:
        """Read the generated file's state: Google advises downloading only once it is ACTIVE."""
        response = await client.get(
            f"{self._api_root(config)}/{job.context['file']}", timeout=self.read_timeout(config)
        )
        _raise_for_status(response)
        file = _json_object(response)
        state = file.get("state")
        if state == "ACTIVE":
            return JobStatus.succeeded(file)
        if state == "FAILED":
            error = file.get("error")
            reason = error.get("message") if isinstance(error, dict) else None
            return JobStatus.failed(f"Gemini Omni could not prepare the video file: {reason or 'no reason given'}")
        return JobStatus.running()

    async def retrieve(
        self,
        client: httpx.AsyncClient,
        job: ProviderJob,
        completed: dict[str, object],
        config: VideoGenerationConfig,
    ) -> ProviderOutput:
        api_key = self.require_api_key(config, "Google API key missing")
        # The URL is built from the configured host, never taken from the answer: the key goes nowhere else.
        url = f"{self._api_root(config)}/{job.context['file']}:download?alt=media"
        response = await fetch_video(url, config, headers={_API_KEY_HEADER: api_key})
        mime_type = completed.get("mimeType")
        asset = VideoAsset(
            data=response.content,
            mime_type=mime_type
            if isinstance(mime_type, str) and mime_type.startswith("video/")
            else _DEFAULT_VIDEO_MIME,
            filename=f"video-gemini-{job.context['file'].removeprefix('files/')[:8]}.mp4",
            metadata={"interaction_id": job.job_id, "file": job.context["file"], "model": job.context["model"]},
        )
        return ProviderOutput(assets=[asset])

    async def health_check(self, config: VideoGenerationConfig) -> bool:
        api_key = config.api_key.get_secret_value() if config.api_key else None
        if not api_key:
            return False
        try:
            async with create_httpx_client(
                timeout=httpx.Timeout(10.0),
                headers={_API_KEY_HEADER: api_key},
            ) as client:
                response = await client.get(f"{self._api_root(config)}/models", params={"pageSize": "1"})
                return response.status_code == 200
        except Exception:
            return False

    @staticmethod
    def _api_root(config: VideoGenerationConfig) -> str:
        return f"{(config.base_url or _DEFAULT_BASE_URL).rstrip('/')}/{_API_VERSION}"
