"""E2E tests for proactive media filtering.

Exercises the real agent-stream pipeline with multimodal input and
verifies STATUS events reach the client.
"""

from __future__ import annotations

import base64
import io
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from tests.api.agent.utils import get_lite_model_selection, get_model_selection

# Minimal 1x1 red PNG
_TINY_PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="


def _make_boundary_jpeg_b64() -> str:
    """Build a noise-heavy JPEG whose raw bytes sit under 4 MiB but whose
    base64 form (~4.4 MiB) exceeds the send-time trigger — a raw-byte check
    would have let it pass, then hit a provider IMAGE_TOO_LARGE."""
    img = Image.effect_noise((1400, 1400), 255).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=100, optimize=False)
    raw = buf.getvalue()
    assert len(raw) < 4 * 1024 * 1024
    assert 4 * ((len(raw) + 2) // 3) > 4 * 1024 * 1024
    return base64.b64encode(raw).decode("ascii")


def _build_image_query(text: str) -> list[dict[str, object]]:
    return [
        {"type": "text", "text": text},
        {
            "type": "image_url",
            "image_url": {"url": f"data:image/png;base64,{_TINY_PNG_B64}"},
        },
    ]


def _collect_stream(
    client: TestClient,
    query: list[dict[str, object]],
    model_selection: dict[str, object],
) -> tuple[list[str], list[dict[str, object]]]:
    request_data: dict[str, object] = {
        "messageId": f"media-msg-{uuid.uuid4().hex[:12]}",
        "chatId": f"media-chat-{uuid.uuid4().hex[:10]}",
        "query": query,
        "modelSelection": model_selection,
        "actionMode": "agent",
        "memoryRequireConfirmation": False,
        "enableMemoryAutoExtraction": False,
    }
    status_events: list[str] = []
    collected: list[dict[str, object]] = []

    with client.stream("POST", "/api/v1/agents/agent-stream", json=request_data, timeout=180.0) as response:
        assert response.status_code == 200, f"Expected 200, got {response.status_code}"
        for line in response.iter_lines():
            if not line or not line.startswith("data: "):
                continue
            try:
                data = json.loads(line[6:])
            except json.JSONDecodeError:
                continue
            if data is None:
                continue
            collected.append(data)
            if data.get("type") == "status":
                step_key = data.get("step_key", "")
                if step_key:
                    status_events.append(str(step_key))

    return status_events, collected


_FLAKY_SIGNALS = (
    "Authentication",
    "Authorization",
    "Cannot connect",
    "Connection error",
    "rate_limit",
    "quota exceeded",
)


def _skip_on_flaky(collected: list[dict[str, object]]) -> None:
    blob = json.dumps(collected)
    for sig in _FLAKY_SIGNALS:
        if sig in blob:
            pytest.skip(f"Upstream flaky: {sig}")


@pytest.fixture(autouse=True)
def _clean_capability_learner():
    from myrm_agent_harness.toolkits.llms.capability_learner import get_capability_learner

    get_capability_learner().clear()
    yield
    get_capability_learner().clear()


@pytest.mark.e2e
def test_proactive_media_stripped_when_vision_disabled(client: TestClient) -> None:
    """supportsVision=false + image -> media_stripped STATUS before LLM call."""
    selection = {**get_model_selection(), "supportsVision": False}
    status_events, collected = _collect_stream(
        client,
        _build_image_query("E2E: reply with one word RED if you see red, else NOIMAGE."),
        selection,
    )
    _skip_on_flaky(collected)
    assert "media_stripped" in status_events, f"Expected media_stripped in STATUS events, got: {status_events}"


@pytest.mark.e2e
def test_learner_triggers_strip_even_when_vision_flag_true(client: TestClient) -> None:
    """Runtime learner rejects_media forces proactive strip."""
    from myrm_agent_harness.toolkits.llms.capability_learner import (
        ModelCapabilityLearner,
        get_capability_learner,
    )

    ModelCapabilityLearner._instance = None
    selection = get_model_selection()
    model_name = str(selection["model"])
    get_capability_learner().learn(model_name, "rejects_media", True)

    selection_with_vision = {**selection, "supportsVision": True}
    status_events, collected = _collect_stream(
        client,
        _build_image_query("E2E learner: one word."),
        selection_with_vision,
    )
    _skip_on_flaky(collected)
    assert "media_stripped" in status_events


@pytest.mark.e2e
def test_text_only_query_never_emits_media_stripped(client: TestClient) -> None:
    selection = {**get_model_selection(), "supportsVision": False}
    status_events, collected = _collect_stream(
        client,
        [{"type": "text", "text": "E2E: reply OK only."}],
        selection,
    )
    _skip_on_flaky(collected)
    assert "media_stripped" not in status_events


@pytest.mark.e2e
def test_no_media_stripped_when_vision_enabled(client: TestClient) -> None:
    """Vision-capable model + supportsVision=true -> no proactive strip notification."""
    selection = {**get_lite_model_selection(), "supportsVision": True}
    status_events, collected = _collect_stream(
        client,
        _build_image_query("E2E: what color? one word only."),
        selection,
    )
    _skip_on_flaky(collected)
    assert "media_stripped" not in status_events, f"Unexpected media_stripped when vision enabled: {status_events}"


@pytest.mark.e2e
def test_boundary_oversized_image_agent_stream_succeeds(client: TestClient) -> None:
    """A boundary-oversized base64 image (raw < 4 MiB, base64 > 4 MiB) must not
    fail the real agent-stream call: send-time compression or the shrink
    fallback keeps the payload within provider limits and the model replies."""
    selection = {**get_lite_model_selection(), "supportsVision": True}
    status_events, collected = _collect_stream(
        client,
        [
            {"type": "text", "text": "E2E boundary image: reply one word only."},
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{_make_boundary_jpeg_b64()}"},
            },
        ],
        selection,
    )
    _skip_on_flaky(collected)
    blob = json.dumps(collected)
    assert "IMAGE_TOO_LARGE" not in blob, f"Provider rejected oversized image: {blob[:500]}"
    assert any(d.get("type") == "message" for d in collected), f"No assistant message received — status events: {status_events}"
