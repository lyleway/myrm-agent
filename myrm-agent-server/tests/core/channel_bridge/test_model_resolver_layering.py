"""Tests for layered user/discovered/legacy model info enrichment and three-state context windows."""

from __future__ import annotations

import pytest
from myrm_agent_harness.api.config import ModelIdentity
from myrm_agent_harness.toolkits.llms.catalog import store

from app.core.channel_bridge.model_resolver import (
    enrich_model_capabilities,
    enrich_model_context_window,
)
from app.core.types import ModelConfig


@pytest.fixture(autouse=True)
def _isolated_catalog_registrations(monkeypatch: pytest.MonkeyPatch) -> None:
    """Registrations a test makes never outlive it."""
    monkeypatch.setattr(store, "_REGISTERED", {})


class TestLayeredEnrichmentAndThreeStateWindow:
    def test_discovered_model_info_bound_to_normalized_url_and_invalidated_on_url_change(self) -> None:
        providers: dict[str, object] = {
            "providers": [
                {
                    "id": "local_vllm",
                    "apiUrl": "http://127.0.0.1:8000/v1/",
                }
            ],
            "discoveredModelInfo": {
                "local_vllm::http://127.0.0.1:8000/v1::qwen3-vl": {
                    "providerId": "local_vllm",
                    "apiUrl": "http://127.0.0.1:8000/v1",
                    "model": "qwen3-vl",
                    "total_context_tokens": 32_768,
                    "is_hard_limit": True,
                    "supports_vision": True,
                    "source": "openai_models",
                }
            },
        }
        identity = ModelIdentity.from_provider_model("local_vllm", "qwen3-vl")
        cfg_same_url = ModelConfig(
            model="openai/qwen3-vl",
            api_key="sk-local",
            base_url="http://127.0.0.1:8000/v1/?api-key=ignored",
            model_identity=identity,
        )
        enriched = enrich_model_context_window(cfg_same_url, providers)
        assert enriched.max_context_tokens == 32_768
        assert enriched.window_source == "declared"

        cap_enriched = enrich_model_capabilities(enriched, providers)
        assert cap_enriched.supports_vision is True

        # Switching base_url immediately invalidates the old endpoint observation -> unknown.
        cfg_other_url = cfg_same_url.model_copy(update={"base_url": "http://127.0.0.1:9000/v1"})
        switched = enrich_model_context_window(cfg_other_url, providers)
        assert switched.max_context_tokens is None
        assert switched.window_source == "unknown"

    def test_legacy_empty_api_shell_never_blinds_catalog_or_discovered_vision(self) -> None:
        providers: dict[str, object] = {
            "customModelInfo": {
                "openai/gpt-4o": {
                    "source": "api",
                    "supports_vision": False,
                    "supports_function_calling": False,
                    "supports_reasoning": False,
                    "supports_audio_input": False,
                    "supports_video_input": False,
                }
            }
        }
        cfg = ModelConfig(
            model="openai/gpt-4o",
            api_key="sk-test",
            model_identity=ModelIdentity.from_provider_model("openai", "gpt-4o"),
        )
        enriched = enrich_model_capabilities(cfg, providers)
        assert enriched.supports_vision is True

    def test_user_window_override_capped_by_confirmed_hard_limit_and_explicit_false_honored(self) -> None:
        providers: dict[str, object] = {
            "customModelInfo": {
                "local_vllm/qwen3-vl": {
                    "source": "user",
                    "max_input_tokens": 128_000,
                    "supports_vision": False,
                }
            },
            "discoveredModelInfo": {
                "local_vllm::http://127.0.0.1:8000/v1::qwen3-vl": {
                    "providerId": "local_vllm",
                    "apiUrl": "http://127.0.0.1:8000/v1",
                    "model": "qwen3-vl",
                    "total_context_tokens": 32_768,
                    "is_hard_limit": True,
                    "supports_vision": True,
                    "source": "openai_models",
                }
            },
        }
        cfg = ModelConfig(
            model="openai/qwen3-vl",
            api_key="sk-local",
            base_url="http://127.0.0.1:8000/v1",
            model_identity=ModelIdentity.from_provider_model("local_vllm", "qwen3-vl"),
        )
        win_cfg = enrich_model_context_window(cfg, providers)
        assert win_cfg.max_context_tokens == 32_768
        assert win_cfg.window_source == "declared"
        cap_cfg = enrich_model_capabilities(win_cfg, providers)
        assert cap_cfg.supports_vision is False

    def test_builtin_cloud_provider_receives_catalog_inferred_while_local_and_custom_stay_unknown(self) -> None:
        sf_cfg = ModelConfig(
            model="openai/deepseek-ai/DeepSeek-V3.2",
            api_key="sk-sf",
            model_identity=ModelIdentity.from_provider_model("siliconflow", "deepseek-ai/DeepSeek-V3.2"),
        )
        sf_enriched = enrich_model_context_window(sf_cfg, None)
        assert sf_enriched.max_context_tokens == 163_840
        assert sf_enriched.window_source == "catalog_inferred"

        custom_cfg = ModelConfig(
            model="openai/gpt-4o",
            api_key="sk-custom",
            model_identity=ModelIdentity.from_provider_model("my_custom_proxy", "gpt-4o"),
        )
        custom_enriched = enrich_model_context_window(custom_cfg, None)
        assert custom_enriched.max_context_tokens is None
        assert custom_enriched.window_source == "unknown"

        ollama_cfg = ModelConfig(
            model="ollama/gpt-4o",
            api_key="sk-local",
            model_identity=ModelIdentity.from_provider_model("ollama", "gpt-4o"),
        )
        ollama_enriched = enrich_model_context_window(ollama_cfg, None)
        assert ollama_enriched.max_context_tokens is None
        assert ollama_enriched.window_source == "unknown"
