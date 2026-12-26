"""Resolve a ModelSelection into a credentialed ModelConfig from the WebUI provider rows.

[INPUT]
- ..models::ModelSelection (POS: provider id, model, base URL and per-request model kwargs)
- .providers::_find_provider_api_key (POS: key lookup when no enabled provider row matches)
- app.core.channel_bridge.model_resolver (POS: active key extraction, provider/model naming, default-model fallback)

[OUTPUT]
- _resolve_model_config: ModelSelection -> ModelConfig; raises ValueError when the provider has no active key
- _resolve_provider_base_url: the base URL from the explicit selection only

[POS]
The single resolver behind `model_config.__init__`: picks the enabled provider row, collects its active keys,
applies base URL, egress proxy and reasoning effort, and enriches the result with the provider's wire metadata.
"""

from __future__ import annotations

import logging

from myrm_agent_harness.api.config import ModelIdentity

from app.core.types import ModelConfig
from app.core.wire.enrich import enrich_model_config

from ..models import ModelSelection
from .providers import _find_provider_api_key

logger = logging.getLogger(__name__)


def _resolve_provider_base_url(
    _provider_id: str,
    selection_base_url: str | None,
) -> str | None:
    """Resolve base URL from explicit selection only."""

    if selection_base_url:
        return selection_base_url

    return None


async def _resolve_model_config(
    selection: ModelSelection,
    providers_dict: dict[str, object] | None,
) -> ModelConfig:
    """Resolve a ModelSelection into a full ModelConfig with API key from WebUI providers."""
    from app.core.channel_bridge.model_resolver import (
        _extract_all_active_keys,
        _to_route_model_id,
        resolve_custom_model_pricing,
    )

    if selection.provider_id == "default" or selection.provider_id == "auto":
        from app.core.channel_bridge.model_resolver import _fallback_model_from_providers

        return _fallback_model_from_providers(providers_dict)

    providers = providers_dict.get("providers") if isinstance(providers_dict, dict) else []
    logger.info(f"Resolving model config for {selection.provider_id}")

    if not isinstance(providers, list) and isinstance(providers, dict):
        # Handle case where providers is a dict (like our injected minimax config)
        if selection.provider_id in providers:
            provider = providers[selection.provider_id]
            # Ensure it has the structure expected later
            if isinstance(provider, dict) and (provider.get("isEnabled") or provider.get("enabled")):
                provider["id"] = selection.provider_id
                providers = [provider]
            else:
                providers = []
        else:
            providers = []

    if not isinstance(providers, list):
        providers = []

    provider = next(
        (p for p in providers if isinstance(p, dict) and p.get("id") == selection.provider_id and p.get("isEnabled")),
        None,
    )

    all_keys: list[str] = []
    egress_proxy: str | None = None
    if provider:
        all_keys = _extract_all_active_keys(provider)
        provider_type = str(provider.get("providerType", "")) or None
        api_url = selection.base_url or str(provider.get("apiUrl", "")) or None
        egress_proxy_raw = provider.get("egressProxy") or provider.get("egress_proxy")
        if egress_proxy_raw and isinstance(egress_proxy_raw, str):
            egress_proxy = egress_proxy_raw.strip() or None
    else:
        fallback_key = _find_provider_api_key(providers_dict, selection.provider_id)

        if fallback_key:
            all_keys = [fallback_key]
            provider_type = None
            api_url = _resolve_provider_base_url(selection.provider_id, selection.base_url)

    if not all_keys:
        raise ValueError(f"No active API key for provider '{selection.provider_id}'")

    full_model = _to_route_model_id(selection.provider_id, selection.model, provider_type)

    effort = selection.reasoning_effort or (
        str(selection.model_kwargs.get("reasoning_effort"))
        if selection.model_kwargs and selection.model_kwargs.get("reasoning_effort") is not None
        else None
    )

    identity = ModelIdentity.from_provider_model(selection.provider_id, selection.model)
    pricing = resolve_custom_model_pricing(full_model, providers_dict, identity=identity)

    return enrich_model_config(
        ModelConfig(
            model=full_model,
            api_key=all_keys[0],
            base_url=api_url,
            egress_proxy=egress_proxy,
            model_kwargs=selection.model_kwargs,
            api_keys=all_keys if len(all_keys) > 1 else None,
            credential_pool_strategy=selection.credential_pool_strategy,
            reasoning_effort=effort,
            model_identity=identity,
            model_pricing=pricing,
        ),
        provider_id=selection.provider_id,
    )
