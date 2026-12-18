"""Wire descriptions of the six video providers, shared by the job conformance tests.

[POS]
Mounts each provider's vendor HTTP exchange (submit, status, result, cancel) on a respx router so one scenario can run
against every adapter. The answers follow each vendor's documented shapes; only the job ids and URLs are made up.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import httpx
import respx
from pydantic import SecretStr

from myrm_agent_harness.toolkits.llms.video.models import VideoGenerationConfig
from myrm_agent_harness.toolkits.llms.video.providers.base import VideoGenerationProvider
from myrm_agent_harness.toolkits.llms.video.providers.fal_provider import FalVideoProvider
from myrm_agent_harness.toolkits.llms.video.providers.google_provider import GoogleOmniProvider
from myrm_agent_harness.toolkits.llms.video.providers.minimax_provider import MiniMaxVideoProvider
from myrm_agent_harness.toolkits.llms.video.providers.qwen_provider import QwenVideoProvider
from myrm_agent_harness.toolkits.llms.video.providers.volcengine_provider import VolcengineSeedanceProvider
from myrm_agent_harness.toolkits.llms.video.providers.xai_provider import XAIGrokProvider
from tests.toolkits.llms.video.google_omni import docs as omni

VIDEO_URL = "https://cdn.example.com/out.mp4"
VIDEO_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"conformance"
FAILURE_MESSAGE = "upstream says no"

_FAL_QUEUE = "https://queue.fal.run/fal-ai/flux-3-video"
_QWEN = "https://dashscope-intl.aliyuncs.com"
_MINIMAX = "https://api.minimax.io"
_VOLCENGINE_TASKS = "https://ark.cn-beijing.volces.com/api/v3/contents/generations/tasks"
_XAI = "https://api.x.ai/v1"


@dataclass(frozen=True)
class Mounted:
    """The routes of one mounted exchange and the answers the vendor gives on its status route."""

    submit: respx.Route
    status: respx.Route
    cancel: respx.Route | None
    submitted: Callable[[], httpx.Response]
    running: Callable[[], httpx.Response]
    finished: Callable[[], httpx.Response]
    failed: Callable[[], httpx.Response]


@dataclass(frozen=True)
class Wire:
    """One provider together with the way its vendor API is mounted."""

    name: str
    provider: Callable[[], VideoGenerationProvider]
    mount: Callable[[respx.MockRouter], Mounted]

    @property
    def cancels(self) -> bool:
        """Whether the vendor documents an interface to cancel a job (the wire then mounts its route)."""
        return self.mount(respx.MockRouter()).cancel is not None

    def config(self) -> VideoGenerationConfig:
        provider = self.provider()
        return VideoGenerationConfig(
            provider=provider.provider_id,
            model=provider.default_model,
            api_key=SecretStr("test-key"),
            poll_interval_seconds=0.005,
            max_poll_attempts=200,
            timeout_seconds=30,
            max_retries=2,
        )


def _json(body: dict[str, object], status_code: int = 200) -> Callable[[], httpx.Response]:
    return lambda: httpx.Response(status_code, json=body)


def _mount_xai(router: respx.MockRouter) -> Mounted:
    submitted = _json({"request_id": "xai-1"})
    return Mounted(
        submit=router.post(f"{_XAI}/videos/generations").mock(return_value=submitted()),
        status=router.get(f"{_XAI}/videos/xai-1"),
        cancel=None,
        submitted=submitted,
        running=_json({"status": "pending"}),
        finished=_json({"status": "done", "video": {"url": VIDEO_URL, "duration": 8}}),
        failed=_json({"status": "failed", "error": {"message": FAILURE_MESSAGE}}),
    )


def _mount_qwen(router: respx.MockRouter) -> Mounted:
    task = {"task_id": "qwen-1"}
    submitted = _json({"output": {**task, "task_status": "PENDING"}})
    return Mounted(
        submit=router.post(f"{_QWEN}/api/v1/services/aigc/video-generation/video-synthesis").mock(
            return_value=submitted()
        ),
        status=router.get(f"{_QWEN}/api/v1/tasks/qwen-1"),
        cancel=router.post(f"{_QWEN}/api/v1/tasks/qwen-1/cancel").mock(return_value=httpx.Response(200, json={})),
        submitted=submitted,
        running=_json({"output": {**task, "task_status": "RUNNING"}}),
        finished=_json({"output": {**task, "task_status": "SUCCEEDED", "video_url": VIDEO_URL}}),
        failed=_json({"output": {**task, "task_status": "FAILED", "message": FAILURE_MESSAGE}}),
    )


def _mount_minimax(router: respx.MockRouter) -> Mounted:
    ok = {"status_code": 0, "status_msg": "success"}
    submitted = _json({"task_id": "mm-1", "base_resp": ok})
    return Mounted(
        submit=router.post(f"{_MINIMAX}/v1/video_generation").mock(return_value=submitted()),
        status=router.get(f"{_MINIMAX}/v1/query/video_generation", params={"task_id": "mm-1"}),
        cancel=None,
        submitted=submitted,
        running=_json({"status": "Processing", "base_resp": ok}),
        finished=_json({"status": "Success", "video_url": VIDEO_URL, "base_resp": ok}),
        failed=_json({"status": "Fail", "base_resp": {"status_code": 0, "status_msg": FAILURE_MESSAGE}}),
    )


def _mount_volcengine(router: respx.MockRouter) -> Mounted:
    submitted = _json({"id": "vol-1"})
    return Mounted(
        submit=router.post(_VOLCENGINE_TASKS).mock(return_value=submitted()),
        status=router.get(f"{_VOLCENGINE_TASKS}/vol-1"),
        cancel=router.delete(f"{_VOLCENGINE_TASKS}/vol-1").mock(return_value=httpx.Response(200, json={})),
        submitted=submitted,
        running=_json({"status": "running"}),
        finished=_json({"status": "succeeded", "content": {"video_url": VIDEO_URL}}),
        failed=_json({"status": "failed", "error": {"message": FAILURE_MESSAGE}}),
    )


def _mount_google(router: respx.MockRouter) -> Mounted:
    """Gemini Omni answers the create call with the finished interaction; the poll reads the generated file's state."""
    submitted = _json(omni.completed_interaction())
    return Mounted(
        submit=router.post(f"{omni.API_ROOT}/interactions").mock(return_value=submitted()),
        status=router.get(f"{omni.API_ROOT}/files/{omni.SAMPLE_FILE_ID}"),
        cancel=None,
        submitted=submitted,
        running=_json(omni.file_resource("PROCESSING")),
        finished=_json(omni.file_resource("ACTIVE")),
        failed=_json(omni.file_resource("FAILED", error={"code": 13, "message": FAILURE_MESSAGE})),
    )


def _mount_fal(router: respx.MockRouter) -> Mounted:
    request_url = "https://queue.fal.run/fal-ai/flux-3-video/requests/fal-1"
    router.get(request_url).mock(return_value=httpx.Response(200, json={"video": {"url": VIDEO_URL}}))
    submitted = _json(
        {
            "request_id": "fal-1",
            "status_url": f"{request_url}/status",
            "response_url": request_url,
            "cancel_url": f"{request_url}/cancel",
        }
    )
    return Mounted(
        submit=router.post(_FAL_QUEUE).mock(return_value=submitted()),
        status=router.get(f"{request_url}/status"),
        cancel=router.put(f"{request_url}/cancel").mock(return_value=httpx.Response(200, json={})),
        submitted=submitted,
        running=_json({"status": "IN_PROGRESS"}),
        finished=_json({"status": "COMPLETED"}),
        failed=_json({"status": "FAILED", "error": FAILURE_MESSAGE}),
    )


WIRES: tuple[Wire, ...] = (
    Wire("xai", XAIGrokProvider, _mount_xai),
    Wire("qwen", QwenVideoProvider, _mount_qwen),
    Wire("minimax", MiniMaxVideoProvider, _mount_minimax),
    Wire("volcengine", VolcengineSeedanceProvider, _mount_volcengine),
    Wire("gemini", GoogleOmniProvider, _mount_google),
    Wire("fal", FalVideoProvider, _mount_fal),
)
