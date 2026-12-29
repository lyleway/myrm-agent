"""Read-only full model-binding inventory and deterministic zero-residual provider cleanup (R10).

[INPUT]
- app.database.models.agent::Agent (POS: persisted Agent profiles and MoA overlays)
- app.database.models::UserConfig (POS: persisted defaultModelConfig and providers bundle)
- app.ai_agents.subagent_presets::load_subagent_presets (POS: YAML subagent presets)
- app.services.agent.moa_preset_resolver::VALID_MOA_PRESET_IDS, iter_all_reference_selections, moa_overlay_from_engine_params (POS: MoA preset reference enumerator)
- app.services.config.encryption::get_encryption_service (POS: UserConfig decryption helper)

[OUTPUT]
- ProviderBindingItem: immutable binding record `(binding_type, binding_id, label, provider_id, model, deep_link, slot_key)`
- BindingCollector: extension protocol reserved for Cron bindings (`topic_10 #61`)
- DEFAULT_MODEL_SLOT_SPECS: canonical 10-slot iterable SSOT for `defaultModelConfig`
- collect_provider_bindings / collect_default_model_bindings: read-only binding inventory aggregator
- clear_provider_from_agent / clear_provider_from_default_model_config / clear_provider_from_user_configs: zero-residual cleanup helpers

[POS]
Business-layer SSOT for provider/model binding discovery and cleanup, consumed by
`app.api.agents.providers` (usage preview & force-delete cleanup) and
`app.services.agent.readiness.resolver` (R11 bound-model deprecation checks). Zero new DB tables.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal
from urllib.parse import quote

from myrm_agent_harness.agent.sub_agents.types import SubagentConfig
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai_agents.subagent_presets import load_subagent_presets
from app.database.models import UserConfig
from app.database.models.agent import Agent
from app.services.agent.moa_preset_resolver import (
    VALID_MOA_PRESET_IDS,
    iter_all_reference_selections,
    moa_overlay_from_engine_params,
)

logger = logging.getLogger(__name__)

BindingType = Literal[
    "agent_primary",
    "agent_fallback",
    "agent_safety_fallback",
    "agent_routing_light",
    "agent_routing_reasoning",
    "agent_moa_preset",
    "subagent_preset",
    "default_model_slot",
    "cron_job",
]


@dataclass(frozen=True, slots=True)
class ProviderBindingItem:
    """Single model/provider binding reference across agents, presets, and default slots."""

    binding_type: BindingType
    binding_id: str
    label: str
    provider_id: str
    model: str
    deep_link: str
    slot_key: str | None = None


BindingCollector = Callable[[AsyncSession, str | None], Awaitable[Sequence[ProviderBindingItem]]]

# Canonical iterable definition of all 10 DefaultModelConfig slots: (slot_key, parent_key_or_none, field_key, label).
DEFAULT_MODEL_SLOT_SPECS: Final[tuple[tuple[str, str | None, str, str], ...]] = (
    ("baseModel", None, "baseModel", "Base Model"),
    ("liteModel", None, "liteModel", "Lite Model"),
    ("fastModeModel", None, "fastModeModel", "Fast Mode Model"),
    ("visionFallbackModel", None, "visionFallbackModel", "Vision Fallback Model"),
    ("videoFallbackModel", None, "videoFallbackModel", "Video Fallback Model"),
    ("codeModel", None, "codeModel", "Code Model"),
    ("longDocModel", None, "longDocModel", "Long Document Model"),
    ("backgroundEvolutionModel", None, "backgroundEvolutionModel", "Background Evolution Model"),
    ("routingConfig.lightModel", "routingConfig", "lightModel", "Smart Routing Light Model"),
    ("routingConfig.reasoningModel", "routingConfig", "reasoningModel", "Smart Routing Reasoning Model"),
)

_AGENT_SELECTION_SLOTS: Final[tuple[tuple[BindingType, str, str, str], ...]] = (
    ("agent_primary", "providerId", "model", "primary"),
    ("agent_fallback", "fallbackProviderId", "fallbackModel", "fallback"),
    ("agent_safety_fallback", "safetyFallbackProviderId", "safetyFallbackModel", "safety_fallback"),
    ("agent_routing_light", "lightProviderId", "lightModel", "routing_light"),
    ("agent_routing_reasoning", "reasoningProviderId", "reasoningModel", "routing_reasoning"),
)


def _agent_deep_link(agent_id: str) -> str:
    return f"/settings/agents?agentId={quote(agent_id, safe='')}#loadout"


def _matches_provider(candidate: str, provider_id: str | None) -> bool:
    if provider_id is None:
        return True
    return candidate == provider_id


def _extract_selection_pair(raw: object) -> tuple[str, str] | None:
    if not isinstance(raw, Mapping):
        return None
    pid = raw.get("providerId")
    model = raw.get("model")
    if isinstance(pid, str) and pid.strip() and isinstance(model, str) and model.strip():
        return pid.strip(), model.strip()
    return None


def _read_slot_dict(config: Mapping[str, object], parent_key: str | None, field_key: str) -> Mapping[str, object] | None:
    container: object = config.get(parent_key) if parent_key else config
    if not isinstance(container, Mapping):
        return None
    raw = container.get(field_key)
    return raw if isinstance(raw, Mapping) else None


def collect_default_model_bindings(
    default_model_config: Mapping[str, object] | None,
    *,
    provider_id: str | None = None,
) -> list[ProviderBindingItem]:
    """Enumerate all bindings across the 10 canonical DefaultModelConfig slots and their fallbacks[] chains."""
    if not isinstance(default_model_config, Mapping):
        return []
    items: list[ProviderBindingItem] = []
    for slot_key, parent_key, field_key, label in DEFAULT_MODEL_SLOT_SPECS:
        slot = _read_slot_dict(default_model_config, parent_key, field_key)
        if slot is None:
            continue
        for role in ("primary", "fallback"):
            pair = _extract_selection_pair(slot.get(role))
            if pair is not None and _matches_provider(pair[0], provider_id):
                items.append(
                    ProviderBindingItem(
                        binding_type="default_model_slot",
                        binding_id=f"{slot_key}.{role}",
                        label=label,
                        provider_id=pair[0],
                        model=pair[1],
                        deep_link="/settings/models?sub=default",
                        slot_key=f"{slot_key}.{role}",
                    )
                )
        raw_fallbacks = slot.get("fallbacks")
        if isinstance(raw_fallbacks, list):
            for idx, entry in enumerate(raw_fallbacks):
                pair = _extract_selection_pair(entry)
                if pair is not None and _matches_provider(pair[0], provider_id):
                    items.append(
                        ProviderBindingItem(
                            binding_type="default_model_slot",
                            binding_id=f"{slot_key}.fallbacks[{idx}]",
                            label=label,
                            provider_id=pair[0],
                            model=pair[1],
                            deep_link="/settings/models?sub=default",
                            slot_key=f"{slot_key}.fallbacks",
                        )
                    )
    return items


def collect_agent_bindings(
    agent: Agent,
    *,
    provider_id: str | None = None,
) -> list[ProviderBindingItem]:
    """Enumerate all provider/model bindings on a single Agent row (primary, fallbacks, routing, MoA presets)."""
    items: list[ProviderBindingItem] = []
    agent_id = str(agent.id)
    agent_label = str(agent.name or agent_id)
    deep_link = _agent_deep_link(agent_id)

    ms = agent.model_selection
    if isinstance(ms, Mapping):
        for btype, pid_key, model_key, slot_suffix in _AGENT_SELECTION_SLOTS:
            raw_pid = ms.get(pid_key)
            raw_model = ms.get(model_key)
            if isinstance(raw_pid, str) and raw_pid.strip() and isinstance(raw_model, str) and raw_model.strip():
                pid = raw_pid.strip()
                if _matches_provider(pid, provider_id):
                    items.append(
                        ProviderBindingItem(
                            binding_type=btype,
                            binding_id=f"{agent_id}:{slot_suffix}",
                            label=agent_label,
                            provider_id=pid,
                            model=raw_model.strip(),
                            deep_link=deep_link,
                            slot_key=slot_suffix,
                        )
                    )

    overlay = moa_overlay_from_engine_params(agent.engine_params if isinstance(agent.engine_params, dict) else None)
    if overlay is not None:
        for ref in iter_all_reference_selections(overlay):
            pair = _extract_selection_pair(ref)
            if pair is not None and _matches_provider(pair[0], provider_id):
                items.append(
                    ProviderBindingItem(
                        binding_type="agent_moa_preset",
                        binding_id=f"{agent_id}:moa:{pair[0]}:{pair[1]}",
                        label=agent_label,
                        provider_id=pair[0],
                        model=pair[1],
                        deep_link=deep_link,
                        slot_key="moa_preset",
                    )
                )
    return items


def collect_subagent_preset_bindings(
    presets: Mapping[str, SubagentConfig],
    *,
    provider_id: str | None = None,
) -> list[ProviderBindingItem]:
    """Enumerate explicit provider/model bindings declared in YAML subagent presets."""
    items: list[ProviderBindingItem] = []
    for preset_id, cfg in sorted(presets.items()):
        raw_model = cfg.model
        if not isinstance(raw_model, str) or "/" not in raw_model:
            continue
        pid, model = raw_model.split("/", 1)
        pid = pid.strip()
        model = model.strip()
        if not pid or not model or not _matches_provider(pid, provider_id):
            continue
        items.append(
            ProviderBindingItem(
                binding_type="subagent_preset",
                binding_id=f"subagent:{preset_id}",
                label=preset_id,
                provider_id=pid,
                model=model,
                deep_link="/settings/agents",
                slot_key="subagent_preset",
            )
        )
    return items


def _decode_user_config_row(row: UserConfig) -> dict[str, object] | None:
    value: object = row.config_value
    if row.is_encrypted:
        from app.services.config.encryption import get_encryption_service

        service = get_encryption_service()
        try:
            if isinstance(value, str):
                value = service.decrypt(value)
            elif isinstance(value, dict) and isinstance(value.get("_cipher"), str):
                value = service.decrypt(value["_cipher"])
            if isinstance(value, dict) and "_cipher" in value and len(value) == 1 and isinstance(value["_cipher"], str):
                value = service.decrypt(value["_cipher"])
        except Exception:
            logger.warning("provider_binding_inventory: failed to decrypt UserConfig %s", row.config_key)
            return None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except Exception:
            return None
    return dict(value) if isinstance(value, dict) else None


async def _load_default_model_config_from_db(db: AsyncSession) -> dict[str, object] | None:
    stmt = select(UserConfig).where(UserConfig.config_key.in_(["defaultModelConfig", "providers"]))
    rows = (await db.execute(stmt)).scalars().all()
    decoded: dict[str, dict[str, object]] = {}
    for row in rows:
        parsed = _decode_user_config_row(row)
        if parsed is not None:
            decoded[row.config_key] = parsed
    split_cfg = decoded.get("defaultModelConfig")
    if isinstance(split_cfg, dict) and split_cfg:
        return split_cfg
    providers_bundle = decoded.get("providers")
    if isinstance(providers_bundle, dict):
        nested = providers_bundle.get("defaultModelConfig")
        if isinstance(nested, dict) and nested:
            return dict(nested)
    return None


async def collect_provider_bindings(
    db: AsyncSession,
    *,
    provider_id: str | None = None,
    default_model_config: Mapping[str, object] | None = None,
    subagent_presets: Mapping[str, SubagentConfig] | None = None,
    extra_collectors: Sequence[BindingCollector] = (),
) -> list[ProviderBindingItem]:
    """Aggregate read-only provider/model bindings across Agents, MoA, subagent presets, default slots, and hooks."""
    items: list[ProviderBindingItem] = []

    agents = (await db.execute(select(Agent))).scalars().all()
    for agent in agents:
        items.extend(collect_agent_bindings(agent, provider_id=provider_id))

    presets = subagent_presets if subagent_presets is not None else load_subagent_presets()
    items.extend(collect_subagent_preset_bindings(presets, provider_id=provider_id))

    dmc = default_model_config if default_model_config is not None else await _load_default_model_config_from_db(db)
    items.extend(collect_default_model_bindings(dmc, provider_id=provider_id))

    for collector in extra_collectors:
        items.extend(await collector(db, provider_id))

    return items


def _clear_provider_from_slot_dict(slot: Mapping[str, object], provider_id: str) -> tuple[dict[str, object], bool]:
    changed = False
    next_slot: dict[str, object] = dict(slot)
    for role in ("primary", "fallback"):
        pair = _extract_selection_pair(next_slot.get(role))
        if pair is not None and pair[0] == provider_id:
            next_slot[role] = None
            changed = True
    raw_fallbacks = next_slot.get("fallbacks")
    if isinstance(raw_fallbacks, list):
        filtered = [
            entry
            for entry in raw_fallbacks
            if not ((pair := _extract_selection_pair(entry)) is not None and pair[0] == provider_id)
        ]
        if len(filtered) != len(raw_fallbacks):
            next_slot["fallbacks"] = filtered
            changed = True
    return next_slot, changed


def clear_provider_from_default_model_config(
    config: Mapping[str, object],
    provider_id: str,
) -> tuple[dict[str, object], bool]:
    """Clear all matching provider references across all 10 canonical DefaultModelConfig slots without auto-rebinding."""
    next_cfg: dict[str, object] = dict(config)
    changed = False
    routing_copy: dict[str, object] | None = None

    for _slot_key, parent_key, field_key, _label in DEFAULT_MODEL_SLOT_SPECS:
        slot = _read_slot_dict(next_cfg, parent_key, field_key)
        if slot is None:
            continue
        cleaned_slot, slot_changed = _clear_provider_from_slot_dict(slot, provider_id)
        if not slot_changed:
            continue
        changed = True
        if parent_key is None:
            next_cfg[field_key] = cleaned_slot
        else:
            if routing_copy is None:
                raw_parent = next_cfg.get(parent_key)
                routing_copy = dict(raw_parent) if isinstance(raw_parent, Mapping) else {}
            routing_copy[field_key] = cleaned_slot

    if routing_copy is not None:
        next_cfg["routingConfig"] = routing_copy
    return next_cfg, changed


def _filter_ref_list(raw: object, provider_id: str) -> tuple[list[object], bool]:
    if not isinstance(raw, list):
        return [], False
    kept = [
        item
        for item in raw
        if not ((pair := _extract_selection_pair(item)) is not None and pair[0] == provider_id)
    ]
    return kept, len(kept) != len(raw)


def clear_provider_from_agent(agent: Agent, provider_id: str) -> bool:
    """Clear every reference to `provider_id` on an Agent (primary, fallback, safety, routing, MoA presets)."""
    changed = False

    ms = agent.model_selection
    if isinstance(ms, Mapping):
        next_ms: dict[str, object] = dict(ms)
        ms_changed = False
        primary_cleared = False
        for btype, pid_key, model_key, _suffix in _AGENT_SELECTION_SLOTS:
            if next_ms.get(pid_key) == provider_id:
                next_ms[pid_key] = None
                next_ms[model_key] = None
                ms_changed = True
                if btype == "agent_primary":
                    primary_cleared = True
        if ms_changed:
            changed = True
            if primary_cleared:
                # Primary model_selection requires providerId+model; drop primary selection when its provider is gone.
                agent.model_selection = None
                if isinstance(agent.model_config, dict) and agent.model_config:
                    agent.model_config = {}
            else:
                agent.model_selection = next_ms

    if isinstance(agent.engine_params, Mapping):
        overlay = moa_overlay_from_engine_params(dict(agent.engine_params))
        if overlay is not None:
            next_overlay: dict[str, object] = dict(overlay)
            overlay_changed = False
            if "reference_model_selections" in next_overlay:
                kept, did_change = _filter_ref_list(next_overlay.get("reference_model_selections"), provider_id)
                if did_change:
                    next_overlay["reference_model_selections"] = kept
                    overlay_changed = True
            raw_presets = next_overlay.get("presets")
            if isinstance(raw_presets, Mapping):
                next_presets: dict[str, object] = dict(raw_presets)
                presets_changed = False
                for preset_id in VALID_MOA_PRESET_IDS:
                    block = next_presets.get(preset_id)
                    if not isinstance(block, Mapping) or "reference_model_selections" not in block:
                        continue
                    kept, did_change = _filter_ref_list(block.get("reference_model_selections"), provider_id)
                    if did_change:
                        next_block = dict(block)
                        next_block["reference_model_selections"] = kept
                        next_presets[preset_id] = next_block
                        presets_changed = True
                if presets_changed:
                    next_overlay["presets"] = next_presets
                    overlay_changed = True
            if overlay_changed:
                next_engine = dict(agent.engine_params)
                next_engine["moa_overlay"] = next_overlay
                agent.engine_params = next_engine
                changed = True

    return changed


async def clear_provider_from_user_configs(db: AsyncSession, provider_id: str) -> bool:
    """Clear matching provider slots from persisted UserConfig `defaultModelConfig` and `providers` bundle."""
    stmt = select(UserConfig).where(UserConfig.config_key.in_(["defaultModelConfig", "providers"]))
    rows = (await db.execute(stmt)).scalars().all()
    if not rows:
        return False
    from app.services.config.encryption import get_encryption_service

    enc = get_encryption_service()
    changed = False
    for row in rows:
        decoded = _decode_user_config_row(row)
        if decoded is None:
            continue
        if row.config_key == "defaultModelConfig":
            cleaned, did_change = clear_provider_from_default_model_config(decoded, provider_id)
            if not did_change:
                continue
            row.config_value = {"_cipher": enc.encrypt(cleaned)} if row.is_encrypted else cleaned
            changed = True
        elif row.config_key == "providers":
            nested = decoded.get("defaultModelConfig")
            if not isinstance(nested, Mapping):
                continue
            cleaned_nested, did_change = clear_provider_from_default_model_config(nested, provider_id)
            if not did_change:
                continue
            next_bundle = dict(decoded)
            next_bundle["defaultModelConfig"] = cleaned_nested
            row.config_value = {"_cipher": enc.encrypt(next_bundle)} if row.is_encrypted else next_bundle
            changed = True
    return changed
