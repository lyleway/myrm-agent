"""Platform-wide model/retrieval config from WebUI (UserConfig DB).

[INPUT]
- app.core.channel_bridge.config_loader::load_user_configs (POS: UserConfig 加载与缓存)
- app.core.channel_bridge.config_loader::load_user_config_entry (POS: 单条已解密 UserConfig；不依赖 LLM 提供商配置)
- app.core.channel_bridge.model_resolver::_extract_stored_api_key (POS: 只取用户存下的密钥)

[OUTPUT]
- load_platform_model_config: WebUI 默认 LLM ModelConfig
- load_platform_evolution_model_config: WebUI 后台自进化与维护 LLM ModelConfig（3级降级）
- load_llm_from_model_config: wire-aware TransportChatModel for any enriched ModelConfig
- load_platform_llm: WebUI default model via load_llm_from_model_config
- load_platform_evolution_llm: WebUI 后台自进化专属 LLM
- webui_model_preflight_warning: local/tauri 启动前 WebUI 模型缺失 warning（不阻塞）
- resolve_xai_search_config: 从 providers 解析 xAI 凭据
- load_platform_embedding_config: WebUI 检索设置中的 embedding 配置，可为空；记忆管理器入口用它，embedding 缺省即关键词模式
- require_platform_embedding_config: 必须依赖真实 embedding 的能力使用的结构检查（缺失即抛 ConfigIncompleteError）
- verify_platform_embedding_ready: embedding 配置结构检查 + 真实探活（不可用即抛 ConfigIncompleteError）

[POS]
业务级模型/检索配置入口。禁止从进程环境读取 LLM/Embedding 密钥。
"""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING

from myrm_agent_harness.api.config import ConfigIncompleteError

from app.core.types import ModelConfig

if TYPE_CHECKING:
    from langchain_core.language_models.chat_models import BaseChatModel
    from myrm_agent_harness.toolkits.retriever.embedding.factory import EmbeddingConfig

logger = logging.getLogger(__name__)


def _user_config_table_exists() -> bool:
    """True when SQLite file exists and user_config table is present."""
    from app.config.settings import settings

    db_path = Path(settings.database.sqlite_path).expanduser()
    if not db_path.is_file():
        return False
    try:
        # ``with connection`` only ends a transaction; ``closing`` is what releases the file handle.
        with closing(sqlite3.connect(str(db_path))) as conn:
            row = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='user_config' LIMIT 1").fetchone()
            return row is not None
    except sqlite3.Error:
        return False


async def load_platform_model_config() -> ModelConfig:
    """Default model from WebUI providers / defaultModelConfig."""
    from app.core.channel_bridge.config_loader import load_user_configs

    configs = await load_user_configs()
    return configs.model_cfg


async def load_llm_from_model_config(
    cfg: ModelConfig,
    *,
    streaming: bool = False,
    temperature: float | None = None,
) -> "BaseChatModel":
    """Build a wire-aware TransportChatModel from an enriched ModelConfig."""
    from myrm_agent_harness.toolkits.llms.core.manager import llm_manager

    resolved = cfg
    if temperature is not None:
        resolved = cfg.model_copy(update={"temperature": temperature})
    return await llm_manager.get_llm_from_config(
        resolved,
        streaming=streaming,
        api_keys=getattr(resolved, "api_keys", None),
    )


async def load_platform_llm(
    *,
    streaming: bool = False,
    temperature: float | None = None,
) -> "BaseChatModel":
    """WebUI default model as a wire-aware TransportChatModel via LLMManager."""
    cfg = await load_platform_model_config()
    return await load_llm_from_model_config(cfg, streaming=streaming, temperature=temperature)


async def load_platform_evolution_model_config() -> ModelConfig:
    """Background evolution model config from WebUI (with 3-tier adaptive fallback)."""
    from app.core.channel_bridge.config_loader import load_user_configs
    from app.core.channel_bridge.config_parsers import extract_background_evolution_model_config

    configs = await load_user_configs()
    evo_cfg = extract_background_evolution_model_config(configs.providers_dict)
    if evo_cfg is not None:
        return evo_cfg
    return configs.model_cfg


async def load_platform_evolution_llm(
    *,
    streaming: bool = False,
    temperature: float | None = 0.0,
) -> "BaseChatModel":
    """WebUI background evolution model as a wire-aware TransportChatModel via LLMManager."""
    cfg = await load_platform_evolution_model_config()
    return await load_llm_from_model_config(cfg, streaming=streaming, temperature=temperature)


def webui_model_preflight_warning() -> str | None:
    """Return a warning if WebUI default model is missing (local/tauri only).

    Skipped under pytest and in sandbox deploy mode. Never blocks startup.
    """
    if os.getenv("PYTEST_CURRENT_TEST"):
        return None

    from app.platform_utils.deployment_capabilities import get_deployment_capabilities

    if get_deployment_capabilities().skips_webui_model_preflight:
        return None

    if not _user_config_table_exists():
        return (
            "WebUI model configuration is not available yet (database not initialized). "
            "Configure Settings > Model Service before using agents."
        )

    try:
        cfg = asyncio.run(load_platform_model_config())
    except ConfigIncompleteError as exc:
        message = exc.user_friendly_message
        if isinstance(message, dict):
            detail = message.get("en") or message.get("zh") or str(exc)
        else:
            detail = str(exc)
        return f"WebUI default model is not configured: {detail} (Settings > Model Service)"
    except Exception as exc:
        logger.debug("WebUI model preflight check failed: %s", exc)
        return "Could not verify WebUI model configuration. Configure Settings > Model Service before using agents."

    api_key = str(cfg.api_key or "").strip()
    model = str(cfg.model or "").strip()
    if not api_key or not model:
        return "WebUI default model is incomplete (missing API key or model name). Configure Settings > Model Service."
    return None


async def load_platform_embedding_config() -> EmbeddingConfig | None:
    """Embedding config from WebUI retrieval settings; ``None`` while none is applied.

    Reads only the ``retrieval`` entry: the full config bundle resolves the default LLM and raises while no
    provider is configured, which would make keyword-mode memory unusable on a fresh install. A retrieval entry
    that cannot be decrypted (key lost) reads as "not configured" so memory still starts in keyword mode.
    """
    from myrm_agent_harness.utils.crypto import DecryptionError

    from app.core.channel_bridge.config_loader import load_user_config_entry
    from app.core.channel_bridge.config_parsers import extract_embedding_config

    try:
        retrieval = await load_user_config_entry("retrieval")
    except DecryptionError:
        logger.warning("Retrieval settings could not be decrypted; embedding stays unconfigured")
        return None
    return extract_embedding_config(retrieval)


async def require_platform_embedding_config() -> EmbeddingConfig:
    """Embedding config from WebUI; raises if not configured."""
    embedding_cfg = await load_platform_embedding_config()
    if embedding_cfg is None:
        raise ConfigIncompleteError(
            user_friendly_message={
                "en": "Embedding model is not configured. Set it in Settings > Retrieval.",
                "zh": "未配置 Embedding 模型，请在设置 > 检索 中配置。",
            },
            technical_details="retrieval settings missing embedding config in WebUI UserConfig",
            resolution_steps=[
                "Go to Settings > Retrieval / Memory",
                "Configure an embedding provider and model",
            ],
            error_code="embedding_not_configured",
        )
    return embedding_cfg


async def verify_platform_embedding_ready() -> EmbeddingConfig:
    """Embedding config from WebUI; raises if missing or unreachable.

    Structural check from ``require_platform_embedding_config`` plus a real
    embedding probe. A memory-on evaluation arm silently degrades to a
    memory-free agent when the embedding backend is unusable (tool_setup
    drops memory tools on any exception), so a configured-but-unreachable
    model would yield a misleading "memory has no effect" result. This
    readiness check is only used by heavy eval entry points, never by the
    shared ``require_platform_embedding_config`` callers.
    """
    from myrm_agent_harness.toolkits.retriever.embedding.factory import get_embedding_service

    embedding_cfg = await require_platform_embedding_config()
    service = get_embedding_service(embedding_cfg)
    try:
        await service.embed("embedding readiness probe")
    except Exception as exc:
        raise ConfigIncompleteError(
            user_friendly_message={
                "en": (
                    "Embedding model is configured but unreachable. Check the model name and API key in Settings > Retrieval."
                ),
                "zh": "Embedding 模型已配置但无法访问，请在设置 > 检索中检查模型名称与 API Key。",
            },
            technical_details=f"embedding readiness probe failed: {exc}",
            resolution_steps=[
                "Go to Settings > Retrieval / Memory",
                "Verify the model name and API key are correct",
                "Verify the provider endpoint is reachable",
            ],
            error_code="embedding_unavailable",
        ) from exc
    return embedding_cfg


def resolve_xai_search_config(
    providers_dict: dict[str, object] | None,
) -> tuple[str, str] | None:
    """Resolve xAI credentials from WebUI providers (no env fallback).

    Only a key the user stored in the provider's ``apiKeys`` counts; a subscription OAuth token is assembled separately.
    """
    if not isinstance(providers_dict, dict):
        return None

    rows = providers_dict.get("providers")
    if not isinstance(rows, list):
        return None

    from app.core.channel_bridge.model_resolver import _extract_stored_api_key

    for row in rows:
        if not isinstance(row, dict):
            continue
        api_url = str(row.get("apiUrl") or row.get("baseUrl") or "").strip()
        provider_id = str(row.get("id") or row.get("routingProfile") or "").lower()
        api_key = _extract_stored_api_key(row)
        if not api_key:
            continue
        if "x.ai" in api_url.lower() or provider_id.startswith("xai"):
            base = api_url.rstrip("/") if api_url else "https://api.x.ai/v1"
            return api_key, base

    return None
