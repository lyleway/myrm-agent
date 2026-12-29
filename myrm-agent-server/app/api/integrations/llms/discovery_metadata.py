"""Extract verified model context limits and input modalities from discovery responses.

[INPUT]
- (pure JSON payload parsing; no network calls)

[OUTPUT]
- DiscoveredModelMetadata: structured per-model token limits and capabilities from endpoint discovery
- extract_models_metadata: extract raw-model-keyed metadata from OpenAI-compatible ``/v1/models`` payloads

[POS]
Pure metadata parser for ``discovery.py``. Strictly separates ``total_context_tokens``,
``max_input_tokens``, ``max_output_tokens``, and ``theoretical_context_tokens`` so fields are never
conflated across vLLM, LM Studio, OpenRouter, and Ollama responses.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, Field

DiscoverySource = Literal["openai_models", "ollama_show", "llamacpp_props"]

_IMAGE_MODALITY_TOKENS: frozenset[str] = frozenset({"image", "images", "vision"})
_AUDIO_MODALITY_TOKENS: frozenset[str] = frozenset({"audio"})
_VIDEO_MODALITY_TOKENS: frozenset[str] = frozenset({"video"})


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if math.isfinite(value) and value > 0:
            return int(value)
        return None
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned.isdigit():
            parsed = int(cleaned)
            return parsed if parsed > 0 else None
    return None


def _normalize_string_list(value: object) -> list[str] | None:
    if not isinstance(value, list):
        return None
    items = [str(item).strip().lower() for item in value if isinstance(item, str) and item.strip()]
    if not items:
        return None
    return list(dict.fromkeys(items))


def _extract_input_modalities(entry: Mapping[str, object]) -> list[str] | None:
    arch = entry.get("architecture")
    if isinstance(arch, Mapping):
        mods = _normalize_string_list(arch.get("input_modalities"))
        if mods:
            return mods

    modalities = entry.get("modalities")
    if isinstance(modalities, Mapping):
        mods = _normalize_string_list(modalities.get("input"))
        if mods:
            return mods
    elif isinstance(modalities, list):
        mods = _normalize_string_list(modalities)
        if mods:
            return mods

    return _normalize_string_list(entry.get("input_modalities"))


def _extract_bool(mapping: Mapping[str, object], *keys: str) -> bool | None:
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, bool):
            return val
    return None


class DiscoveredModelMetadata(BaseModel):
    """Per-model metadata observed directly from an endpoint discovery response."""

    source: DiscoverySource = Field(default="openai_models")
    total_context_tokens: int | None = Field(
        default=None,
        description="Endpoint-reported total context window (e.g. context_length, max_model_len, max_context_length)",
    )
    max_input_tokens: int | None = Field(
        default=None,
        description="Endpoint-reported confirmed input token limit (e.g. max_input_tokens, Ollama runtime num_ctx)",
    )
    max_output_tokens: int | None = Field(
        default=None,
        description="Endpoint-reported max completion/output tokens (never substituted for context window)",
    )
    theoretical_context_tokens: int | None = Field(
        default=None,
        description="Model architecture theoretical context length when runtime context is unconfirmed",
    )
    is_hard_limit: bool = Field(
        default=False,
        description="True when the endpoint confirmed a hard deployment limit (vLLM max_model_len, LM Studio max_context_length, Ollama num_ctx)",
    )
    input_modalities: list[str] | None = Field(default=None)
    supports_vision: bool | None = Field(default=None)
    supports_function_calling: bool | None = Field(default=None)
    supports_reasoning: bool | None = Field(default=None)
    supports_audio_input: bool | None = Field(default=None)
    supports_video_input: bool | None = Field(default=None)

    def has_useful_data(self) -> bool:
        return any(
            value is not None
            for value in (
                self.total_context_tokens,
                self.max_input_tokens,
                self.max_output_tokens,
                self.theoretical_context_tokens,
                self.input_modalities,
                self.supports_vision,
                self.supports_function_calling,
                self.supports_reasoning,
                self.supports_audio_input,
                self.supports_video_input,
            )
        )


def _extract_model_entries(payload: object) -> list[Mapping[str, object]]:
    if isinstance(payload, Mapping):
        for key in ("data", "models"):
            raw = payload.get(key)
            if isinstance(raw, list):
                return [item for item in raw if isinstance(item, Mapping) and (item.get("id") or item.get("key"))]
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, Mapping) and (item.get("id") or item.get("key"))]
    return []


def _extract_lm_studio_loaded_context(entry: Mapping[str, object]) -> int | None:
    """Extract confirmed active context length from LM Studio ``/api/v1/models`` ``loaded_instances``."""
    raw_instances = entry.get("loaded_instances")
    if not isinstance(raw_instances, list):
        return None
    lengths: list[int] = []
    for inst in raw_instances:
        if not isinstance(inst, Mapping):
            continue
        cfg = inst.get("config")
        if not isinstance(cfg, Mapping):
            continue
        ctx = _positive_int(cfg.get("context_length"))
        if ctx is not None:
            lengths.append(ctx)
    return min(lengths) if lengths else None


def _parse_single_entry(entry: Mapping[str, object]) -> DiscoveredModelMetadata | None:
    raw_top_provider = entry.get("top_provider")
    top_provider: Mapping[str, object] = raw_top_provider if isinstance(raw_top_provider, Mapping) else {}
    raw_limits = entry.get("limits")
    limits: Mapping[str, object] = raw_limits if isinstance(raw_limits, Mapping) else {}
    capabilities_raw = entry.get("capabilities")

    # Confirmed active context length from LM Studio loaded_instances takes precedence over static caps.
    lms_loaded_ctx = _extract_lm_studio_loaded_context(entry)
    # Deployment hard limits (LM Studio loaded_instances, vLLM max_model_len, LM Studio max_context_length)
    vllm_or_lms_limit = _positive_int(entry.get("max_model_len")) or _positive_int(entry.get("max_context_length"))
    theoretical_ctx = vllm_or_lms_limit if (lms_loaded_ctx is not None and vllm_or_lms_limit and vllm_or_lms_limit > lms_loaded_ctx) else None
    total_ctx = (
        lms_loaded_ctx
        or vllm_or_lms_limit
        or _positive_int(top_provider.get("context_length"))
        or _positive_int(entry.get("context_length"))
        or _positive_int(entry.get("context_window"))
        or _positive_int(limits.get("context"))
    )
    max_input = (
        lms_loaded_ctx
        or _positive_int(entry.get("max_input_tokens"))
        or _positive_int(entry.get("input_token_limit"))
        or _positive_int(limits.get("max_input_tokens"))
    )
    max_output = (
        _positive_int(top_provider.get("max_completion_tokens"))
        or _positive_int(entry.get("max_output_tokens"))
        or _positive_int(entry.get("max_completion_tokens"))
        or _positive_int(entry.get("output_token_limit"))
        or _positive_int(limits.get("output"))
    )

    input_modalities = _extract_input_modalities(entry)
    supports_vision = _extract_bool(entry, "supports_vision", "vision")
    supports_function_calling = _extract_bool(entry, "supports_function_calling", "tool_call", "tools")
    supports_reasoning = _extract_bool(entry, "supports_reasoning", "reasoning")
    supports_audio_input = _extract_bool(entry, "supports_audio_input")
    supports_video_input = _extract_bool(entry, "supports_video_input")

    if isinstance(capabilities_raw, Mapping):
        if supports_vision is None:
            supports_vision = _extract_bool(capabilities_raw, "vision", "supports_vision")
        if supports_function_calling is None:
            supports_function_calling = _extract_bool(
                capabilities_raw, "tools", "tool_use", "function_calling", "supports_function_calling"
            )
        if supports_reasoning is None:
            supports_reasoning = _extract_bool(capabilities_raw, "reasoning", "thinking", "supports_reasoning")
    elif isinstance(capabilities_raw, list):
        caps_set = {str(c).strip().lower() for c in capabilities_raw if isinstance(c, str) and c.strip()}
        if caps_set:
            if supports_vision is None:
                supports_vision = "vision" in caps_set
            if supports_function_calling is None:
                supports_function_calling = bool(caps_set & {"tools", "tool_use", "function_calling"})
            if supports_reasoning is None and ("thinking" in caps_set or "reasoning" in caps_set):
                supports_reasoning = True

    supported_params = _normalize_string_list(entry.get("supported_parameters"))
    if supported_params:
        param_set = set(supported_params)
        if supports_function_calling is None and ("tools" in param_set or "tool_choice" in param_set):
            supports_function_calling = True
        if supports_reasoning is None and ("reasoning" in param_set or "include_reasoning" in param_set):
            supports_reasoning = True

    if input_modalities:
        mod_set = set(input_modalities)
        if supports_vision is None:
            supports_vision = bool(mod_set & _IMAGE_MODALITY_TOKENS)
        if supports_audio_input is None:
            supports_audio_input = bool(mod_set & _AUDIO_MODALITY_TOKENS)
        if supports_video_input is None:
            supports_video_input = bool(mod_set & _VIDEO_MODALITY_TOKENS)

    meta = DiscoveredModelMetadata(
        source="openai_models",
        total_context_tokens=total_ctx,
        max_input_tokens=max_input,
        max_output_tokens=max_output,
        theoretical_context_tokens=theoretical_ctx,
        is_hard_limit=(lms_loaded_ctx is not None or vllm_or_lms_limit is not None),
        input_modalities=input_modalities,
        supports_vision=supports_vision,
        supports_function_calling=supports_function_calling,
        supports_reasoning=supports_reasoning,
        supports_audio_input=supports_audio_input,
        supports_video_input=supports_video_input,
    )
    return meta if meta.has_useful_data() else None


def extract_models_metadata(payload: object) -> dict[str, DiscoveredModelMetadata]:
    """Extract verified per-model metadata keyed by raw model ID from a ``/v1/models`` response."""
    result: dict[str, DiscoveredModelMetadata] = {}
    for entry in _extract_model_entries(payload):
        model_id = str(entry.get("id") or entry.get("key") or "").strip()
        if not model_id:
            continue
        parsed = _parse_single_entry(entry)
        if parsed is not None:
            result[model_id] = parsed
    return result
