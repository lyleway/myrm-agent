"""Unit tests for enrich_model_capabilities (supports_vision wiring)."""

from __future__ import annotations

from app.core.channel_bridge.model_resolver import enrich_model_capabilities
from app.core.types import ModelConfig


def _base_cfg() -> ModelConfig:
    return ModelConfig(model="minimax/MiniMax-M2.7", api_key="sk-test")


def test_selection_supports_vision_overrides() -> None:
    cfg = enrich_model_capabilities(_base_cfg(), None, selection_supports_vision=True)
    assert cfg.supports_vision is True


def test_custom_model_info_supports_vision() -> None:
    providers = {
        "customModelInfo": {
            "minimax/MiniMax-M2.7": {"supports_vision": True},
        }
    }
    cfg = enrich_model_capabilities(_base_cfg(), providers)
    assert cfg.supports_vision is True


def test_provider_slash_model_key_uses_exact_identity_without_cross_provider_leak() -> None:
    from myrm_agent_harness.api.config import ModelIdentity

    providers: dict[str, object] = {
        "customModelInfo": {
            "custom_vision/mimo-v2.5-pro": {"supports_vision": True},
            "custom_text/mimo-v2.5-pro": {"supports_vision": False},
        }
    }
    vision_cfg = ModelConfig(
        model="openai/mimo-v2.5-pro",
        api_key="k",
        model_identity=ModelIdentity.from_provider_model("custom_vision", "mimo-v2.5-pro"),
    )
    text_cfg = ModelConfig(
        model="openai/mimo-v2.5-pro",
        api_key="k",
        model_identity=ModelIdentity.from_provider_model("custom_text", "mimo-v2.5-pro"),
    )
    other_cfg = ModelConfig(
        model="openai/mimo-v2.5-pro",
        api_key="k",
        model_identity=ModelIdentity.from_provider_model("custom_other", "mimo-v2.5-pro"),
    )
    assert enrich_model_capabilities(vision_cfg, providers).supports_vision is True
    assert enrich_model_capabilities(text_cfg, providers).supports_vision is False
    assert enrich_model_capabilities(other_cfg, providers).supports_vision is False


def test_model_config_reasoning_effort_roundtrip() -> None:
    cfg = ModelConfig(model="deepseek/deepseek-v4-pro", api_key="k", reasoning_effort="max")
    assert cfg.reasoning_effort == "max"
    dumped = cfg.model_dump(by_alias=True)
    assert dumped["reasoningEffort"] == "max"
    restored = ModelConfig.model_validate(dumped)
    assert restored.reasoning_effort == "max"
