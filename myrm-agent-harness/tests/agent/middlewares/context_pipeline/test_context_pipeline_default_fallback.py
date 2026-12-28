"""Diagnostic visibility when dynamic context pipeline falls back to default_max_context_tokens."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import TypedDict, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain.agents.middleware import ModelRequest, ModelResponse
from langchain_core.messages import HumanMessage
from langgraph.runtime import Runtime

from myrm_agent_harness.agent.context_management.pipeline import ProcessorContext
from myrm_agent_harness.agent.context_management.pipeline.base import BaseProcessor
from myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_middleware import (
    create_context_pipeline_middleware,
)

_MOD = "myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_middleware"


class _RuntimeContext(TypedDict, total=False):
    chat_id: str
    max_context_tokens: int


class _NoOpProcessor(BaseProcessor):
    @property
    def name(self) -> str:
        return "noop"

    async def should_process(self, context: ProcessorContext) -> bool:
        return False

    async def process(self, context: ProcessorContext) -> ProcessorContext:
        return context


def _mock_llm(model_name: str = "minimax/MiniMax-Unlisted-Preview") -> MagicMock:
    llm = MagicMock()
    llm.model = model_name
    llm.api_base = ""
    llm.max_input_tokens = None
    return llm


def _make_request(llm: MagicMock, *, max_context_tokens: int | None) -> ModelRequest[None]:
    ctx: _RuntimeContext = {"chat_id": "chat-fallback"}
    if max_context_tokens is not None:
        ctx["max_context_tokens"] = max_context_tokens
    return cast(
        "ModelRequest[None]",
        ModelRequest(model=llm, messages=[HumanMessage(content="hi")], runtime=Runtime(context=ctx)),
    )


@pytest.mark.asyncio
async def test_unknown_context_window_logs_default_fallback_once_per_pipeline_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    llm = _mock_llm("minimax/MiniMax-Unlisted-Preview")
    built_windows: list[int] = []

    def _fake_build_processors(**kwargs: object) -> list[BaseProcessor]:
        built_windows.append(int(cast("int", kwargs["max_context_tokens"])))
        return [_NoOpProcessor()]

    with (
        patch(f"{_MOD}.build_default_processors", side_effect=_fake_build_processors),
        patch(
            f"{_MOD}.resolve_cache_ttl_prune_policy",
            return_value=SimpleNamespace(model_family="default", config=None),
        ),
        caplog.at_level(logging.WARNING, logger=_MOD),
    ):
        middleware = create_context_pipeline_middleware(llm=llm)
        handler = AsyncMock(return_value=ModelResponse(result=[]))

        await middleware.awrap_model_call(_make_request(llm, max_context_tokens=None), handler)
        await middleware.awrap_model_call(_make_request(llm, max_context_tokens=None), handler)

    assert built_windows == [128_000]
    warnings = [r for r in caplog.records if "source=default_fallback" in r.getMessage()]
    assert len(warnings) == 1
    assert "minimax/MiniMax-Unlisted-Preview" in warnings[0].getMessage()
    assert "128000" in warnings[0].getMessage()


@pytest.mark.asyncio
async def test_known_context_window_does_not_log_default_fallback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    llm = _mock_llm("minimax/MiniMax-M3.1-Flash-Preview")

    with (
        patch(f"{_MOD}.build_default_processors", return_value=[_NoOpProcessor()]),
        patch(
            f"{_MOD}.resolve_cache_ttl_prune_policy",
            return_value=SimpleNamespace(model_family="default", config=None),
        ),
        caplog.at_level(logging.WARNING, logger=_MOD),
    ):
        middleware = create_context_pipeline_middleware(llm=llm)
        handler = AsyncMock(return_value=ModelResponse(result=[]))

        await middleware.awrap_model_call(_make_request(llm, max_context_tokens=1_000_000), handler)

    assert "source=default_fallback" not in caplog.text
