"""AgentProfile → AgentResponse serialization helpers.

[INPUT]
myrm_agent_harness.backends.profiles.types::AgentProfile (POS: Agent 配置模型)
database.dto::AgentResponse, ModelSelection, ... (POS: API 响应契约)

[OUTPUT]
_to_agent_response, _metadata_as_mapping, _build_model_selection 等工具函数

[POS]
Agent 序列化共享层。被 agent.py / agent_portability.py / templates.py 引用。
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, cast, get_args

from myrm_agent_harness.backends.profiles.types import AgentProfile

from app.core.memory.adapters.policy import memory_policy_to_dict
from app.database.dto import (
    AgentMemoryPolicyConfig,
    AgentResponse,
    AgentSessionPolicyConfig,
    AgentTypeLiteral,
    CommandBindingConfig,
    ModelSelection,
    SecurityPresetLiteral,
    SkillConfig,
    normalize_workspace_policy,
)
from app.services.agent.agent_service import HIDDEN_SYSTEM_PROMPT

_BusyInputMode = Literal["redirect", "steer", "queue"]
_BUSY_INPUT_MODES: tuple[_BusyInputMode, ...] = get_args(_BusyInputMode)


def _metadata_as_mapping(agent: AgentProfile) -> dict[str, object]:
    raw = agent.metadata
    if not raw:
        return {}
    return {str(k): v for k, v in raw.items()}


def _meta_str(meta: dict[str, object], key: str) -> str | None:
    v = meta.get(key)
    return v if isinstance(v, str) else None


def _meta_str_list(meta: dict[str, object], key: str, *, default: list[str] | None = None) -> list[str]:
    v = meta.get(key)
    if isinstance(v, list):
        return [str(x) for x in v]
    return list(default or [])


def _meta_str_list_or_none(meta: dict[str, object], key: str) -> list[str] | None:
    v = meta.get(key)
    if v is None:
        return None
    if isinstance(v, list):
        return [str(x) for x in v]
    return None


def _meta_float_or_none(meta: dict[str, object], key: str) -> float | None:
    v = meta.get(key)
    return float(v) if isinstance(v, (int, float, str)) else None


def _meta_busy_input_mode(meta: dict[str, object]) -> _BusyInputMode | None:
    v = meta.get("busy_input_mode")
    return next((mode for mode in _BUSY_INPUT_MODES if mode == v), None)


def _response_skill_configs(raw: dict[str, dict[str, object]] | None) -> dict[str, SkillConfig] | None:
    if raw is None:
        return None
    return {skill_id: SkillConfig.model_validate(cfg) for skill_id, cfg in raw.items()}


def _meta_dict_or_none(meta: dict[str, object], key: str) -> dict[str, object] | None:
    v = meta.get(key)
    if isinstance(v, dict):
        return {str(k2): val for k2, val in v.items()}
    return None


def _meta_list_or_empty(meta: dict[str, object], key: str) -> list[dict[str, object]]:
    v = meta.get(key)
    if isinstance(v, list):
        return [item for item in v if isinstance(item, dict)]
    return []


def _meta_list_or_none(meta: dict[str, object], key: str) -> list[dict[str, str]] | None:
    v = meta.get(key)
    if isinstance(v, list) and v:
        return [item for item in v if isinstance(item, dict)]
    return None


def _response_memory_policy(agent: AgentProfile) -> AgentMemoryPolicyConfig | None:
    raw = memory_policy_to_dict(agent.memory_policy)
    if raw is None:
        return None
    return AgentMemoryPolicyConfig.model_validate(raw)


def _response_session_policy(
    metadata: dict[str, object],
) -> AgentSessionPolicyConfig | None:
    raw = metadata.get("session_policy")
    if not isinstance(raw, dict):
        return None
    return AgentSessionPolicyConfig.model_validate(raw)


def _build_model_selection(model: str | None, metadata: dict[str, object]) -> ModelSelection | None:
    """Build ModelSelection from stored model_selection JSON or fallback to basic."""
    full = metadata.get("model_selection_full")
    if isinstance(full, dict) and full.get("model"):
        return ModelSelection(
            providerId=full.get("providerId", "auto"),
            model=full["model"],
            fallbackProviderId=full.get("fallbackProviderId"),
            fallbackModel=full.get("fallbackModel"),
            safetyFallbackProviderId=full.get("safetyFallbackProviderId"),
            safetyFallbackModel=full.get("safetyFallbackModel"),
            modelKwargs=full.get("modelKwargs"),
            routingEnabled=full.get("routingEnabled"),
            lightProviderId=full.get("lightProviderId"),
            lightModel=full.get("lightModel"),
            reasoningProviderId=full.get("reasoningProviderId"),
            reasoningModel=full.get("reasoningModel"),
        )
    if model:
        return ModelSelection(providerId="auto", model=model)
    return None


def _resolve_enabled_builtin_tools(agent: AgentProfile) -> list[str] | None:
    """Resolve enabled builtin tool IDs from AgentProfile (tools_allowed or metadata)."""
    if agent.tools_allowed is not None:
        return list(agent.tools_allowed)
    return _meta_str_list_or_none(_metadata_as_mapping(agent), "enabled_builtin_tools")


def _to_agent_response(
    agent: AgentProfile,
    show_system_prompt: bool = False,
    snapshot_count: int = 0,
    snapshot_saved: bool | None = None,
) -> AgentResponse:
    """Convert AgentProfile to API response DTO."""
    metadata = _metadata_as_mapping(agent)
    system_prompt = agent.system_prompt
    enabled_tools = _resolve_enabled_builtin_tools(agent)

    # The metadata bag is untyped JSON: the casts below name the shape AgentResponse validates at construction.
    return AgentResponse(
        id=agent.id,
        user_id="local",
        name=agent.display_name or agent.id,
        description=agent.description,
        avatar_url=agent.avatar,
        home_directory=_meta_str(metadata, "home_directory"),
        is_built_in=agent.built_in,
        agent_type=cast(AgentTypeLiteral, metadata.get("agent_type", "individual") or "individual"),
        system_prompt=system_prompt if show_system_prompt else HIDDEN_SYSTEM_PROMPT,
        mcp_ids=_meta_str_list(metadata, "mcp_ids", default=[]),
        mcp_tool_selections=cast(dict[str, list[str]] | None, _meta_dict_or_none(metadata, "mcp_tool_selections")),
        skill_ids=agent.skills or [],
        skill_configs=_response_skill_configs(agent.skill_configs),
        enabled_builtin_tools=enabled_tools,
        browser_source=_meta_str(metadata, "browser_source"),
        dialog_policy=_meta_str(metadata, "dialog_policy"),
        session_recording=_meta_str(metadata, "session_recording"),
        auto_restore_domains=_meta_str_list(metadata, "auto_restore_domains", default=[]),
        suggestion_prompts=_meta_str_list_or_none(metadata, "suggestion_prompts"),
        model_selection=_build_model_selection(agent.model, metadata),
        security_overrides=_meta_dict_or_none(metadata, "security_overrides"),
        default_security_preset=cast(SecurityPresetLiteral | None, _meta_str(metadata, "default_security_preset")),
        subagent_ids=_meta_str_list(metadata, "subagent_ids", default=[]),
        max_iterations=agent.max_iterations,
        workspace_policy=normalize_workspace_policy(metadata.get("workspace_policy")),
        memory_policy=_response_memory_policy(agent),
        session_policy=_response_session_policy(metadata),
        engine_params=_meta_dict_or_none(metadata, "engine_params"),
        is_pareto_preset=bool(metadata.get("is_pareto_preset", False)),
        cost_reduction_ratio=_meta_float_or_none(metadata, "cost_reduction_ratio"),
        openapi_services=_meta_list_or_empty(metadata, "openapi_services"),
        command_bindings=(
            [
                CommandBindingConfig(
                    command_name=b.command_name,
                    skill_ids=list(b.skill_ids),
                    description=b.description,
                    aliases=list(b.aliases),
                    instruction=b.instruction,
                )
                for b in agent.command_bindings
            ]
            if agent.command_bindings
            else None
        ),
        notify_targets=_meta_list_or_none(metadata, "notify_targets"),
        busy_input_mode=_meta_busy_input_mode(metadata),
        cron_post_run_verify=bool(metadata.get("cron_post_run_verify", False)),
        allow_discovery=bool(metadata.get("allow_discovery", True)),
        created_at=agent.created_at or datetime.now(),
        updated_at=agent.updated_at or datetime.now(),
        snapshot_count=snapshot_count,
        snapshot_saved=snapshot_saved,
    )
