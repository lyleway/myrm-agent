"""Tests for Ollama /v1 num_ctx guard and native /api/chat explicit window forwarding (R5)."""

from __future__ import annotations

from myrm_agent_harness.core.config.model_identity import ModelIdentity, ResolvedModelMetadata
from myrm_agent_harness.toolkits.llms.core.llm import create_chat_model
from myrm_agent_harness.toolkits.llms.utils.model_utils import resolve_model_context_window


def test_openai_route_to_ollama_v1_never_injects_num_ctx_or_misreports_64k() -> None:
    llm = create_chat_model(
        "openai/qwen3:8b",
        base_url="http://127.0.0.1:11434/v1",
        api_key="__myrm_local_no_auth__",
        streaming=True,
    )
    extra_body = getattr(llm, "extra_body", None) or {}
    assert "options" not in extra_body
    resolved = resolve_model_context_window(llm)
    assert resolved.tokens is None
    assert resolved.source == "unknown"


def test_native_ollama_without_explicit_window_does_not_blindly_inject_64k() -> None:
    llm = create_chat_model(
        "ollama/qwen3:8b",
        base_url="http://127.0.0.1:11434",
        api_key="__myrm_local_no_auth__",
        streaming=True,
    )
    extra_body = getattr(llm, "extra_body", None) or {}
    assert "options" not in extra_body


def test_native_ollama_with_explicit_resolved_window_forwards_actual_num_ctx() -> None:
    meta = ResolvedModelMetadata(
        identity=ModelIdentity.from_provider_model("ollama", "qwen3:8b"),
        max_context_tokens=16_384,
        window_source="declared",
    )
    llm = create_chat_model(
        "ollama/qwen3:8b",
        base_url="http://127.0.0.1:11434",
        api_key="__myrm_local_no_auth__",
        streaming=True,
        resolved_metadata=meta,
    )
    extra_body = getattr(llm, "extra_body", None) or {}
    assert extra_body["options"]["num_ctx"] == 16_384
    resolved = resolve_model_context_window(llm)
    assert resolved.tokens == 16_384
    assert resolved.source == "declared"
