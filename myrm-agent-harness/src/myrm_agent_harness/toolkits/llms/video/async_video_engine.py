"""Async video generation tools that return task_id instead of blocking.

[INPUT]
- models::VideoGenerationConfig (POS: shared video engine configuration; its run_chain names the configs a request tries)
- providers::get_registry (POS: finds the provider whose run deadline a config gets)
- tasks::SQLiteTaskStore, Task, TaskStatus (POS: generic async job queue)
- media_task_types::TASK_TYPE_VIDEO_GENERATE (POS: media async job type SSOT)

[OUTPUT]
- AsyncVideoGenerationTools: Non-blocking enqueue adapter for video generation.
- PayloadPostprocessor: Optional server hook to seal sensitive payload fields before persist.

[POS]
Async video enqueue adapter. It snapshots execution config into Task.payload and
returns immediately so the frontend can track progress through TaskStore + SSE.
"""

from __future__ import annotations

import logging
import math
import uuid
from collections.abc import Callable, Sequence

from myrm_agent_harness.toolkits.llms.media_task_types import TASK_TYPE_VIDEO_GENERATE
from myrm_agent_harness.toolkits.tasks import SQLiteTaskStore, Task, TaskStatus

from .models import VideoGenerationConfig
from .providers import ProviderRegistry, get_registry

logger = logging.getLogger(__name__)

PayloadPostprocessor = Callable[[dict[str, object]], dict[str, object]]

# Resolving references and storing the result run inside the worker's deadline but outside every provider run.
_WORKER_OVERHEAD_SECONDS = 120


def _run_deadline_seconds(registry: ProviderRegistry, config: VideoGenerationConfig) -> int:
    """Whole seconds one run of ``config`` may take: its provider's run deadline, or the config's own if unregistered."""
    provider = registry.get(config.provider)
    seconds = provider.run_deadline_seconds(config) if provider else config.timeout_seconds
    return max(math.ceil(seconds), 1)


class AsyncVideoGenerationTools:
    """Async video generation tools for non-blocking Agent integration."""

    def __init__(
        self,
        config: VideoGenerationConfig,
        task_store: SQLiteTaskStore,
        *,
        payload_postprocessor: PayloadPostprocessor | None = None,
    ) -> None:
        self._config = config
        self._task_store = task_store
        self._payload_postprocessor = payload_postprocessor

    @classmethod
    def _serialize_config(
        cls,
        config: VideoGenerationConfig,
        *,
        include_fallbacks: bool,
    ) -> dict[str, object]:
        gateway_raw = config.gateway_config.model_dump(by_alias=False) if config.gateway_config else None
        api_key: str | None = None
        if config.api_key is not None:
            api_key = config.api_key.get_secret_value()

        serialized: dict[str, object] = {
            "provider": config.provider,
            "model": config.model,
            "api_key": api_key,
            "base_url": config.base_url,
            "timeout_seconds": config.timeout_seconds,
            "poll_interval_seconds": config.poll_interval_seconds,
            "max_poll_attempts": config.max_poll_attempts,
            "max_retries": config.max_retries,
            "gateway_config": gateway_raw,
            "default_aspect_ratio": config.default_aspect_ratio,
            "default_resolution": config.default_resolution,
            "default_duration_seconds": config.default_duration_seconds,
            "max_download_bytes": config.max_download_bytes,
        }

        if include_fallbacks:
            serialized["fallback_configs"] = [
                cls._serialize_config(fallback, include_fallbacks=False) for fallback in config.fallback_configs
            ]

        return serialized

    def _execution_config_payload(self) -> dict[str, object]:
        return self._serialize_config(self._config, include_fallbacks=True)

    def _worker_deadline_seconds(self, provider: str | None, model: str | None) -> int:
        """Backstop deadline of the whole task: every config the request can try gets its full run deadline.

        It must outlast the chain the generator will run, an explicit provider or model included: when the worker's
        deadline fires first it cancels the run mid-flight and the failure reaches the user without the upstream job
        it left behind.
        """
        registry = get_registry()
        chain = self._config.run_chain(provider, model)
        return sum(_run_deadline_seconds(registry, cfg) for cfg in chain) + _WORKER_OVERHEAD_SECONDS

    async def generate_video(
        self,
        prompt: str,
        *,
        provider: str | None = None,
        model: str | None = None,
        duration_seconds: int | None = None,
        aspect_ratio: str | None = None,
        resolution: str | None = None,
        enable_audio: bool | None = None,
        reference_images: list[str] | None = None,
        reference_videos: list[str] | None = None,
        extra_params: dict[str, object] | None = None,
        allowed_roots: Sequence[str] | None = None,
        user_id: str = "local",
        agent_id: str | None = None,
        chat_id: str | None = None,
    ) -> str:
        """Enqueue a video generation task and return its id.

        References (``reference_images`` / ``reference_videos``) are resolved by the worker, not here;
        ``allowed_roots`` is the snapshot of folders it may read file references from.
        """
        task_id = f"vid-{uuid.uuid4().hex[:8]}"
        payload: dict[str, object] = {
            "prompt": prompt,
            "provider_override": provider,
            "model_override": model,
            "duration_seconds": duration_seconds,
            "aspect_ratio": aspect_ratio,
            "resolution": resolution,
            "enable_audio": enable_audio,
            "reference_images": reference_images,
            "reference_videos": reference_videos,
            "extra_params": extra_params,
            **self._execution_config_payload(),
        }
        if allowed_roots:
            payload["allowed_roots"] = list(allowed_roots)
        if agent_id:
            payload["agent_id"] = agent_id
        if chat_id:
            payload["chat_id"] = chat_id
        if self._payload_postprocessor is not None:
            payload = self._payload_postprocessor(payload)

        task = Task(
            task_id=task_id,
            task_type=TASK_TYPE_VIDEO_GENERATE,
            user_id=user_id,
            status=TaskStatus.PENDING,
            payload=payload,
            priority=5,
            timeout=self._worker_deadline_seconds(provider, model),
        )
        await self._task_store.create_task(task)
        logger.info("Created video generation task: %s", task_id)
        return task_id


__all__ = ["AsyncVideoGenerationTools", "PayloadPostprocessor"]
