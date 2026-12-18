"""Shared fixtures of the FAL.ai provider tests.

[POS]
Config and response builders plus the patch targets the FAL.ai provider tests share.
"""

from __future__ import annotations

import httpx
from pydantic import SecretStr

from myrm_agent_harness.toolkits.llms.video.models import VideoGenerationConfig

CLIENT = "myrm_agent_harness.toolkits.llms.video.providers.fal_provider.create_httpx_client"
SECURE_GET = "myrm_agent_harness.toolkits.llms.video.providers._download.secure_get"


def cfg(**kwargs: object) -> VideoGenerationConfig:
    defaults: dict[str, object] = {
        "provider": "fal",
        "model": "fal-ai/flux-3-video",
        "api_key": SecretStr("test-fal-key"),
        "base_url": "https://queue.fal.run",
        "timeout_seconds": 30,
    }
    defaults.update(kwargs)
    return VideoGenerationConfig(**defaults)  # type: ignore[arg-type]


def response(status_code: int, **kwargs: object) -> httpx.Response:
    """A response bound to its request, as every response a real client returns is."""
    return httpx.Response(status_code, request=httpx.Request("GET", "https://queue.fal.run/"), **kwargs)  # type: ignore[arg-type]
