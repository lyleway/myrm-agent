"""Tests for MEDIA_REJECTED Turn 1/2 vision-fallback closure, endpoint isolation, and gateway error patterns (R9)."""

from __future__ import annotations

from dataclasses import dataclass, field
from unittest.mock import AsyncMock, patch

import pytest
from langchain_core.messages import BaseMessage, HumanMessage

from myrm_agent_harness.agent.context_management.pipeline.base import ProcessorContext
from myrm_agent_harness.agent.context_management.pipeline.processors.media_filter import MediaFilterProcessor
from myrm_agent_harness.agent.context_management.pipeline.processors.vision_fallback_processor import (
    VisionFallbackProcessor,
)
from myrm_agent_harness.agent.streaming.recovery.stream_recovery_oneshot import OneshotRecoveryMixin
from myrm_agent_harness.toolkits.llms.allowed_tools_capability import normalize_model_capability_key
from myrm_agent_harness.toolkits.llms.capability_learner import ModelCapabilityLearner, get_capability_learner
from myrm_agent_harness.toolkits.llms.errors.classifier import classify_failover_reason
from myrm_agent_harness.toolkits.llms.errors.error_types import FailoverReason


@dataclass
class _FakeStreamContext:
    agent_input: dict[str, object] = field(default_factory=dict)
    message_id: str = "msg-r9"
    merged_context: dict[str, object] = field(default_factory=dict)
    llm_info: dict[str, str | None] | None = None


class _FakeCompactor:
    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []

    async def put(self, event: dict[str, object]) -> None:
        self.events.append(event)


class _FakeError(Exception):
    def __init__(self, msg: str, status_code: int = 400) -> None:
        super().__init__(msg)
        self.status_code = status_code


class _FakeRecovery(OneshotRecoveryMixin):
    def __init__(self, ctx: _FakeStreamContext, compactor: _FakeCompactor) -> None:
        self._ctx = ctx  # type: ignore[assignment]
        self._compactor = compactor  # type: ignore[assignment]
        self.streaming_final_answer = True


class _StubVisionEngine:
    def __init__(self, description: str = "A red chart showing quarterly growth.") -> None:
        self.description = description
        self.calls: int = 0

    async def describe_image_b64(self, _b64: str, _mime: str, *, prompt: str = "") -> str:
        self.calls += 1
        return self.description


@pytest.fixture(autouse=True)
def _reset_learner() -> None:
    ModelCapabilityLearner._instance = None


def _image_messages() -> list[BaseMessage]:
    return [
        HumanMessage(
            content=[
                {"type": "text", "text": "What is in this screenshot?"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}},
            ]
        )
    ]


async def test_turn1_media_rejected_runs_vision_fallback_even_when_supports_vision_true_and_closes_turn2() -> None:
    relay_base = "https://relay-a.example.test/v1/"
    official_base = "https://api.openai.com/v1"
    engine = _StubVisionEngine("Diagram of microservices")
    vision_cfg = {"model": "openai/gpt-4o-mini", "api_key": "sk-vision"}

    # --- Turn 1: primary claims supports_vision=True, hits MEDIA_REJECTED on relay_base ---
    turn1_messages = _image_messages()
    ctx = _FakeStreamContext(
        agent_input={"messages": turn1_messages},
        merged_context={
            "supports_vision": True,
            "vision_fallback_model_cfg": vision_cfg,
            "base_url": relay_base,
        },
        llm_info={"model_name": "openai/gpt-4o", "base_url": relay_base},
    )
    compactor = _FakeCompactor()
    recovery = _FakeRecovery(ctx, compactor)

    with patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.vision_fallback_processor.create_vision_fallback_engine",
        return_value=engine,
    ):
        recovered = await recovery._handle_media_rejected(
            _FakeError("Invalid content type: image_url is not supported by this route"),
            attempted=False,
        )

    assert recovered is True
    assert engine.calls == 1
    assert compactor.events[-1]["step_key"] == "vision_fallback_recovery"
    # Image block was converted to text analysis rather than stripped to placeholder.
    content1 = turn1_messages[0].content
    assert isinstance(content1, list)
    assert any(
        isinstance(part, dict) and "[Image Analysis]:" in str(part.get("text", ""))
        for part in content1
    )

    # Endpoint-isolated key was learned on relay_base, NOT official_base.
    relay_key = normalize_model_capability_key("openai/gpt-4o", api_base=relay_base)
    official_key = normalize_model_capability_key("openai/gpt-4o", api_base=official_base)
    learner = get_capability_learner()
    assert learner.get(relay_key, "rejects_media") is True
    assert learner.get(official_key, "rejects_media", False) is False

    # --- Turn 2 on relay_base: VisionFallbackProcessor proactively converts BEFORE MediaFilter strips ---
    turn2_messages = _image_messages()
    vf_processor = VisionFallbackProcessor()
    mf_processor = MediaFilterProcessor()

    turn2_ctx = ProcessorContext(
        messages=turn2_messages,
        user_query="",
        merged_context={"vision_fallback_model_cfg": vision_cfg},
        metadata={
            "model_name": "openai/gpt-4o",
            "base_url": relay_base,
            "supports_vision": True,
            "vision_fallback_model_cfg": vision_cfg,
        },
    )
    assert await vf_processor.should_process(turn2_ctx) is True

    with patch(
        "myrm_agent_harness.agent.context_management.pipeline.processors.vision_fallback_processor.create_vision_fallback_engine",
        return_value=engine,
    ):
        await vf_processor.process(turn2_ctx)

    assert engine.calls == 2
    assert "vision_fallback" in turn2_ctx.operations

    # Running MediaFilterProcessor afterward has nothing left to strip.
    with patch("myrm_agent_harness.utils.event_utils.dispatch_custom_event", new=AsyncMock()) as dispatch_mock:
        await mf_processor.process(turn2_ctx)
    dispatch_mock.assert_not_awaited()
    content2 = turn2_messages[0].content
    assert isinstance(content2, list)
    assert any(
        isinstance(part, dict) and "Diagram of microservices" in str(part.get("text", ""))
        for part in content2
    )

    # --- Endpoint isolation: official_base is NOT polluted by relay_base learning ---
    official_ctx = ProcessorContext(
        messages=_image_messages(),
        user_query="",
        merged_context={"vision_fallback_model_cfg": vision_cfg},
        metadata={
            "model_name": "openai/gpt-4o",
            "base_url": official_base,
            "supports_vision": True,
            "vision_fallback_model_cfg": vision_cfg,
        },
    )
    assert await vf_processor.should_process(official_ctx) is False
    await mf_processor.process(official_ctx)
    # Official endpoint preserves the raw image block.
    assert any(
        isinstance(part, dict) and part.get("type") == "image_url"
        for part in official_ctx.messages[0].content
    )


@pytest.mark.parametrize(
    "message",
    [
        "This model does not accept image inputs.",
        "Error 400: image_url is unsupported on this gateway.",
        "Unsupported part type: input_image",
        "This is a text-only model and only supports text messages.",
        "模型不支持图片输入，请移除图片后重试。",
    ],
)
def test_classifier_recognizes_common_gateway_media_rejected_patterns(message: str) -> None:
    assert classify_failover_reason(_FakeError(message, status_code=400)) == FailoverReason.MEDIA_REJECTED
