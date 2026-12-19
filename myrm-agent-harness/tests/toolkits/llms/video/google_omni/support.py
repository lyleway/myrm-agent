"""Helpers of the Google Gemini Omni provider tests.

[POS]
A config, response builders and one-shot drivers of the provider's submit and poll hooks that the Omni test modules
share.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import httpx
from pydantic import SecretStr

from myrm_agent_harness.toolkits.llms.video.models import (
    JobStatus,
    ProviderJob,
    VideoGenerationConfig,
    VideoRequest,
)
from myrm_agent_harness.toolkits.llms.video.providers.google_provider import GoogleOmniProvider
from tests.toolkits.llms.video.google_omni import docs

if TYPE_CHECKING:
    import respx

DOWNLOAD_TARGET = "myrm_agent_harness.toolkits.llms.video.providers._download.secure_get"
VIDEO_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"omni"
JOB = ProviderJob(job_id=docs.SAMPLE_INTERACTION_ID, context={"file": f"files/{docs.SAMPLE_FILE_ID}", "model": "m"})


def cfg(**kwargs: object) -> VideoGenerationConfig:
    defaults: dict[str, object] = {
        "provider": "gemini",
        "model": "gemini-omni-1.2-flash",
        "api_key": SecretStr("test-key"),
        "poll_interval_seconds": 0.0,
        "timeout_seconds": 30,
    }
    defaults.update(kwargs)
    return VideoGenerationConfig(**defaults)  # type: ignore[arg-type]


def ok(body: object) -> httpx.Response:
    return httpx.Response(200, json=body)


def video_response() -> httpx.Response:
    """The answer of a successful download, bound to its request as every real response is."""
    return httpx.Response(200, content=VIDEO_BYTES, request=httpx.Request("GET", docs.SAMPLE_VIDEO_URI))


def sent(route: respx.Route) -> dict[str, object]:
    """The JSON body of the last request the route received."""
    body: dict[str, object] = json.loads(route.calls.last.request.content)
    return body


async def submit(router: respx.MockRouter, answer: httpx.Response) -> ProviderJob:
    """Send one create call that ``answer`` replies to and return the job the provider takes from the reply."""
    router.post(f"{docs.API_ROOT}/interactions").mock(return_value=answer)
    config = cfg()
    provider = GoogleOmniProvider()
    request = VideoRequest(prompt="a fox", config=config, idempotency_key="key-1")
    async with provider.open_client(config) as client:
        return await provider.submit(client, request)


async def poll(router: respx.MockRouter, answer: httpx.Response) -> JobStatus:
    """Read the sample file once, with ``answer`` as the reply."""
    router.get(docs.FILE_URL).mock(return_value=answer)
    config = cfg()
    provider = GoogleOmniProvider()
    async with provider.open_client(config) as client:
        return await provider.poll(client, JOB, config)
