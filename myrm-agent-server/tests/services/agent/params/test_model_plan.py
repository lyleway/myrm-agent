"""Unit tests for finalize_model_plan per-fallback independent capability & window enrichment.

[INPUT]
- app.services.agent.params.conversion.model_plan::ModelPlan, finalize_model_plan (POS: agent turn model slot plan)
- app.services.agent.params.models::AgentRequest, ModelSelection (POS: request DTOs)

[OUTPUT]
- Verifies selection_supports_vision applies only to the matched request selection and never leaks to subsequent
  fallback chain members (both primary and lite fallback chains).
- Verifies dual providers sharing a rewritten wire route name are not erroneously collapsed in fallback chains.

[POS]
Server unit test covering independent multi-tier fallback enrichment in model_plan.py.
"""

from __future__ import annotations

from myrm_agent_harness.core.config.model_identity import ModelIdentity

from app.core.types import ModelConfig
from app.services.agent.params.conversion.model_plan import ModelPlan, finalize_model_plan
from app.services.agent.params.models import AgentRequest, ModelSelection


def _providers_with_two_fallbacks() -> dict[str, object]:
    return {
        "providers": [
            {
                "id": "provider_vision",
                "providerType": "openai-like",
                "isEnabled": True,
                "apiUrl": "https://vision.example.test/v1",
                "apiKeys": [{"key": "sk-vision", "isActive": True}],
                "enabledModels": ["shared-model"],
            },
            {
                "id": "provider_text",
                "providerType": "openai-like",
                "isEnabled": True,
                "apiUrl": "https://text.example.test/v1",
                "apiKeys": [{"key": "sk-text", "isActive": True}],
                "enabledModels": ["shared-model", "text-only-2"],
            },
        ],
        "defaultModelConfig": {
            "baseModel": {
                "primary": {"providerId": "provider_vision", "model": "shared-model"},
                "fallbacks": [
                    {"providerId": "provider_vision", "model": "shared-model"},
                    {"providerId": "provider_text", "model": "text-only-2"},
                ],
            },
            "liteModel": {
                "primary": {"providerId": "provider_vision", "model": "shared-model"},
                "fallbacks": [
                    {"providerId": "provider_vision", "model": "shared-model"},
                    {"providerId": "provider_text", "model": "text-only-2"},
                ],
            },
        },
        "customModelInfo": {
            "provider_vision/shared-model": {"supports_vision": True, "max_input_tokens": 200_000},
            "provider_text/shared-model": {"supports_vision": False, "max_input_tokens": 64_000},
            "provider_text/text-only-2": {"supports_vision": False, "max_input_tokens": 32_000},
        },
    }


def test_finalize_model_plan_does_not_leak_fallback_selection_vision_to_chain_tail() -> None:
    """Selection supports_vision=True on fallback 1 must leave text-only fallback 2 as supports_vision=False."""
    providers_dict = _providers_with_two_fallbacks()
    request = AgentRequest.model_validate(
        {
            "message_id": "msg-plan-1",
            "fallback_model_selection": ModelSelection(
                provider_id="provider_vision",
                model="shared-model",
                supports_vision=True,
            ),
            "fallback_lite_model_selection": ModelSelection(
                provider_id="provider_vision",
                model="shared-model",
                supports_vision=True,
            ),
        }
    )

    primary_cfg = ModelConfig(
        model="openai/shared-model",
        api_key="sk-vision",
        base_url="https://vision.example.test/v1",
        model_identity=ModelIdentity.from_provider_model("provider_vision", "shared-model"),
    )
    fb1_cfg = ModelConfig(
        model="openai/shared-model",
        api_key="sk-vision",
        base_url="https://vision.example.test/v1",
        model_identity=ModelIdentity.from_provider_model("provider_vision", "shared-model"),
    )
    fb_lite1_cfg = ModelConfig(
        model="openai/shared-model",
        api_key="sk-vision",
        base_url="https://vision.example.test/v1",
        model_identity=ModelIdentity.from_provider_model("provider_vision", "shared-model"),
    )
    plan = ModelPlan(
        model_cfg=primary_cfg,
        fallback_model_cfg=fb1_cfg,
        fallback_lite_model_cfg=fb_lite1_cfg,
    )

    finalize_model_plan(request, plan, providers_dict)

    assert plan.fallback_model_cfgs is not None
    assert len(plan.fallback_model_cfgs) == 2
    assert plan.fallback_model_cfgs[0].supports_vision is True
    assert plan.fallback_model_cfgs[0].max_context_tokens == 200_000
    assert plan.fallback_model_cfgs[1].supports_vision is False
    assert plan.fallback_model_cfgs[1].max_context_tokens == 32_000
    assert plan.fallback_model_cfg == plan.fallback_model_cfgs[0]

    assert plan.fallback_lite_model_cfgs is not None
    assert len(plan.fallback_lite_model_cfgs) == 2
    assert plan.fallback_lite_model_cfgs[0].supports_vision is True
    assert plan.fallback_lite_model_cfgs[1].supports_vision is False
    assert plan.fallback_lite_model_cfg == plan.fallback_lite_model_cfgs[0]


def test_finalize_model_plan_keeps_two_providers_sharing_same_wire_model_name() -> None:
    """Fallback deduplication must distinguish providers that rewrite to the same ``openai/...`` wire route."""
    providers_dict = _providers_with_two_fallbacks()
    base_slot = providers_dict["defaultModelConfig"]
    assert isinstance(base_slot, dict)
    base_slot["baseModel"]["fallbacks"] = [
        {"providerId": "provider_text", "model": "shared-model"},
    ]
    request = AgentRequest.model_validate(
        {
            "message_id": "msg-plan-2",
            "fallback_model_selection": ModelSelection(
                provider_id="provider_vision",
                model="shared-model",
                supports_vision=True,
            ),
        }
    )
    plan = ModelPlan(
        model_cfg=ModelConfig(
            model="openai/shared-model",
            api_key="sk-vision",
            base_url="https://vision.example.test/v1",
            model_identity=ModelIdentity.from_provider_model("provider_vision", "shared-model"),
        ),
        fallback_model_cfg=ModelConfig(
            model="openai/shared-model",
            api_key="sk-vision",
            base_url="https://vision.example.test/v1",
            model_identity=ModelIdentity.from_provider_model("provider_vision", "shared-model"),
        ),
    )

    finalize_model_plan(request, plan, providers_dict)

    assert plan.fallback_model_cfgs is not None
    assert len(plan.fallback_model_cfgs) == 2
    assert plan.fallback_model_cfgs[0].model_identity == ModelIdentity("provider_vision", "shared-model")
    assert plan.fallback_model_cfgs[0].supports_vision is True
    assert plan.fallback_model_cfgs[1].model_identity == ModelIdentity("provider_text", "shared-model")
    assert plan.fallback_model_cfgs[1].supports_vision is False
    assert plan.fallback_model_cfgs[1].max_context_tokens == 64_000


async def test_resolve_and_finalize_model_plan_never_inherits_default_window_for_selected_model() -> None:
    """Switching from a 1M default model to a 32K Ollama or unknown custom model must keep each model's own window."""
    from app.services.agent.params.conversion.model_plan import resolve_model_plan

    providers_dict: dict[str, object] = {
        "providers": [
            {
                "id": "gemini",
                "isEnabled": True,
                "apiKey": "k-gem",
                "apiUrl": "https://generativelanguage.googleapis.com",
                "enabledModels": ["gemini-2.5-pro"],
            },
            {
                "id": "ollama",
                "isEnabled": True,
                "apiKey": "ollama",
                "apiUrl": "http://localhost:11434",
                "enabledModels": ["qwen3:8b"],
            },
            {
                "id": "custom_vllm",
                "providerType": "openai_compatible",
                "isEnabled": True,
                "apiKey": "k-vllm",
                "apiUrl": "http://10.0.0.5:8000/v1",
                "enabledModels": ["internal-small-32k"],
            },
        ],
        "discoveredModelInfo": {
            "ollama::http://localhost:11434::qwen3:8b": {
                "providerId": "ollama",
                "apiUrl": "http://localhost:11434",
                "model": "qwen3:8b",
                "max_input_tokens": 32_768,
                "is_hard_limit": True,
                "observedAt": "2026-12-26T00:00:00Z",
            },
        },
        "defaultModelConfig": {
            "baseModel": {"primary": {"providerId": "gemini", "model": "gemini-2.5-pro"}},
        },
    }

    async def _resolve(selection: ModelSelection, _pdict: dict[str, object] | None) -> ModelConfig:
        base_url = "http://localhost:11434" if selection.provider_id == "ollama" else "http://10.0.0.5:8000/v1"
        return ModelConfig(
            model=f"{selection.provider_id}/{selection.model}",
            api_key="k",
            base_url=base_url,
            model_identity=ModelIdentity.from_provider_model(selection.provider_id, selection.model),
        )

    ollama_req = AgentRequest.model_validate(
        {
            "message_id": "msg-plan-ollama",
            "model_selection": ModelSelection(provider_id="ollama", model="qwen3:8b"),
        }
    )
    ollama_plan = await resolve_model_plan(ollama_req, providers_dict, resolve=_resolve)
    finalize_model_plan(ollama_req, ollama_plan, providers_dict)
    assert ollama_plan.model_cfg.max_context_tokens == 32_768
    assert ollama_plan.model_cfg.window_source == "declared"

    unknown_req = AgentRequest.model_validate(
        {
            "message_id": "msg-plan-unknown",
            "model_selection": ModelSelection(provider_id="custom_vllm", model="internal-small-32k"),
        }
    )
    unknown_plan = await resolve_model_plan(unknown_req, providers_dict, resolve=_resolve)
    finalize_model_plan(unknown_req, unknown_plan, providers_dict)
    assert unknown_plan.model_cfg.max_context_tokens is None
    assert unknown_plan.model_cfg.window_source == "unknown"
    resolved_meta = unknown_plan.model_cfg.to_resolved_metadata()
    assert resolved_meta is not None and resolved_meta.window_source == "unknown"
