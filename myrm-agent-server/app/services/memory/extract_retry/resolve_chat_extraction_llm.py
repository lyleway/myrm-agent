"""Resolve extraction LLMs for a chat using the same path as GeneralAgent factory.

[INPUT]
app.services.chat.chat_service::ChatService (POS: chat metadata)
app.ai_agents.general_agent.llm_factory::create_agent_llms (POS: LLM 实例工厂)
app.services.agent.profile.profile_resolver::AgentProfileResolver (POS: 统一智能体配置解析服务)

[OUTPUT]
resolve_chat_extraction_llm: Returns (main_llm, extraction_llm) aligned with auto-extract.
resolve_import_extraction_llm: Agent-scoped extraction model for the model-assisted import lane (no chat required).

[POS]
Business-layer SSOT for manual memory extract retry. Mirrors factory lite LLM resolution
(chat agent main model + user lite model) without building GeneralAgent.
Per-turn privacy_routing is not replayed (requires live AgentRequest).
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from myrm_agent_harness.api.config import ConfigIncompleteError

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel

    from app.core.channel_bridge.config_loader import UserConfigs
    from app.core.types import ModelConfig

logger = logging.getLogger(__name__)


async def _resolve_main_model_cfg(
    agent_id: str | None,
    providers_dict: dict[str, object] | None,
    configs: "UserConfigs | None",
) -> "ModelConfig":
    from app.core.channel_bridge.model_resolver import resolve_model_config

    model_cfg = resolve_model_config(providers_dict)
    if configs and configs.model_cfg and configs.model_cfg.max_context_tokens is not None:
        model_cfg = model_cfg.model_copy(update={"max_context_tokens": configs.model_cfg.max_context_tokens})

    if not agent_id:
        return model_cfg

    from app.services.agent.profile.profile_resolver import get_agent_profile_resolver

    resolved = await get_agent_profile_resolver().resolve(agent_id)
    if resolved is None or not resolved.model:
        return model_cfg

    if resolved.model_kwargs:
        from app.services.agent.params.model_config import _resolve_model_config
        from app.services.agent.params.models import ModelSelection

        agent_model_selection = ModelSelection(
            provider_id="auto",
            model=resolved.model,
            model_kwargs=resolved.model_kwargs,
        )
        try:
            return await _resolve_model_config(agent_model_selection, providers_dict)
        except Exception:
            logger.warning(
                "Failed to resolve agent model '%s' with kwargs for chat extraction, keeping default",
                resolved.model,
            )
            return model_cfg

    from app.core.channel_bridge.model_resolver import (
        resolve_model_config as _resolve_override_model,
    )

    try:
        return _resolve_override_model(providers_dict, model_override=resolved.model)
    except Exception:
        logger.warning(
            "Failed to resolve agent model '%s' for chat extraction, keeping default",
            resolved.model,
        )
        return model_cfg


async def _resolve_lite_model_cfg(
    providers_dict: dict[str, object] | None,
) -> "ModelConfig | None":
    if not providers_dict:
        return None

    default_model_cfg = providers_dict.get("defaultModelConfig")
    if not isinstance(default_model_cfg, dict):
        return None

    lite_model = default_model_cfg.get("liteModel")
    if not isinstance(lite_model, dict):
        return None

    selection = lite_model.get("primary") or lite_model.get("selection")
    if not isinstance(selection, dict):
        return None

    provider_id = selection.get("providerId")
    model = selection.get("model")
    if not provider_id or not model:
        return None

    raw_kwargs = lite_model.get("modelKwargs")
    model_kwargs = raw_kwargs if isinstance(raw_kwargs, dict) else None

    from app.services.agent.params.model_config import _resolve_model_config
    from app.services.agent.params.models import ModelSelection

    lite_selection = ModelSelection(
        provider_id=str(provider_id),
        model=str(model),
        model_kwargs=model_kwargs,
    )
    try:
        return await _resolve_model_config(lite_selection, providers_dict)
    except ValueError:
        logger.warning("Failed to resolve lite model for chat extraction, proceeding without it")
        return None


async def _load_configs_if_provider_configured() -> "UserConfigs | None":
    """User configs, or None while no LLM provider is configured.

    ``load_user_configs`` resolves the default model eagerly and raises when providers are missing. Callers here
    treat that as "no model to resolve" so memory keeps working in its model-free mode on a fresh install.
    """
    from app.core.channel_bridge.config_loader import load_user_configs

    try:
        return await load_user_configs()
    except ConfigIncompleteError:
        return None


async def resolve_platform_dedup_llm() -> "BaseChatModel | None":
    """Platform lite model for memory SmartDeduplicator when caller passes no dedup_llm."""
    from app.ai_agents.general_agent.llm_factory import create_agent_llms
    from app.core.channel_bridge.model_resolver import enrich_model_context_window, resolve_model_config

    configs = await _load_configs_if_provider_configured()
    providers_dict = configs.providers_dict if configs else None
    if not providers_dict:
        return None

    lite_model_cfg = await _resolve_lite_model_cfg(providers_dict)
    if lite_model_cfg is None:
        return None

    model_cfg = enrich_model_context_window(resolve_model_config(providers_dict), providers_dict)
    lite_model_cfg = enrich_model_context_window(lite_model_cfg, providers_dict)
    _, lite_llm, _, _, _ = await create_agent_llms(
        model_cfg,
        lite_model_cfg,
        None,
        None,
    )
    return lite_llm


_platform_dedup_llm: "BaseChatModel | None" = None
_platform_dedup_llm_resolved: bool = False
_platform_dedup_llm_lock = asyncio.Lock()


async def get_platform_dedup_llm() -> "BaseChatModel | None":
    """Process-wide singleton platform lite LLM for memory dedup (stable manager cache keys)."""
    global _platform_dedup_llm, _platform_dedup_llm_resolved

    if _platform_dedup_llm_resolved:
        return _platform_dedup_llm

    async with _platform_dedup_llm_lock:
        if _platform_dedup_llm_resolved:
            return _platform_dedup_llm
        _platform_dedup_llm = await resolve_platform_dedup_llm()
        _platform_dedup_llm_resolved = True
        return _platform_dedup_llm


def invalidate_platform_dedup_llm_cache() -> None:
    """Clear the process-wide platform dedup LLM singleton (e.g. after lite model config change)."""
    global _platform_dedup_llm, _platform_dedup_llm_resolved

    _platform_dedup_llm = None
    _platform_dedup_llm_resolved = False


def reset_platform_dedup_llm_for_test() -> None:
    """Test-only alias for invalidate_platform_dedup_llm_cache."""
    invalidate_platform_dedup_llm_cache()


async def resolve_import_extraction_llm(agent_id: str | None) -> "BaseChatModel | None":
    """Model for the model-assisted import lane, or None when nothing is configured.

    Mirrors the chat extraction resolution (agent model override, lite model,
    context window enrichment) without requiring a chat, so the migration wizard
    can offer model extraction before any conversation exists.
    """
    from app.ai_agents.general_agent.llm_factory import create_agent_llms
    from app.core.channel_bridge.model_resolver import enrich_model_context_window

    configs = await _load_configs_if_provider_configured()
    providers_dict = configs.providers_dict if configs else None
    if not providers_dict:
        return None

    try:
        model_cfg = await _resolve_main_model_cfg(agent_id, providers_dict, configs)
        lite_model_cfg = await _resolve_lite_model_cfg(providers_dict)
        model_cfg = enrich_model_context_window(model_cfg, providers_dict)
        if lite_model_cfg is not None:
            lite_model_cfg = enrich_model_context_window(lite_model_cfg, providers_dict)
        llm, _, _, _, _ = await create_agent_llms(model_cfg, lite_model_cfg, None, None)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Import extraction model unavailable: %s", exc)
        return None
    return llm


async def resolve_chat_extraction_llm(
    chat_id: str,
) -> tuple["BaseChatModel", "BaseChatModel"]:
    """Resolve main and extraction LLMs for a chat (factory-aligned SSOT)."""
    from app.ai_agents.general_agent.llm_factory import create_agent_llms
    from app.core.channel_bridge.config_loader import load_user_configs
    from app.core.channel_bridge.model_resolver import enrich_model_context_window
    from app.services.chat.chat_service import ChatService

    resolved_chat_id = chat_id.strip()
    if not resolved_chat_id:
        raise ValueError("Chat id is required")

    chat = await ChatService.get_chat_metadata(resolved_chat_id)
    if chat is None:
        raise ValueError("Chat not found")

    configs = await load_user_configs()
    providers_dict = configs.providers_dict if configs else None

    model_cfg = await _resolve_main_model_cfg(chat.agent_id, providers_dict, configs)
    lite_model_cfg = await _resolve_lite_model_cfg(providers_dict)

    model_cfg = enrich_model_context_window(model_cfg, providers_dict)
    if lite_model_cfg is not None:
        lite_model_cfg = enrich_model_context_window(lite_model_cfg, providers_dict)

    llm, lite_llm, _, _, _ = await create_agent_llms(
        model_cfg,
        lite_model_cfg,
        None,
        None,
    )
    return llm, lite_llm
