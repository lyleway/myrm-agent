"""Execution fingerprint — server inputs for harness runtime spec hashing.

[INPUT]
- app.ai_agents.general_agent.agent::GeneralAgent (POS: 通用 Agent 核心实现)

[OUTPUT]
- compute_execution_fingerprint, build_execution_scope_key

[POS]
execution_cache 指纹层。将影响 build_general_agent 输出的模型/技能/凭证轨道/MCP/安全/
记忆/工具/检索/媒体/隐私路由配置稳定哈希为 scope key（凭证轨道决定技能后端按哪个凭证池
判定技能可用性，构建期固化）；模型类字段统一经 _model_sig 提取 build
固化签名（排除 api_key/api_keys 等凭据；纳入 temperature、model_kwargs 与
credential_pool_strategy——前者固化进 LLM 实例、后者固化进 CredentialPool，均 build
期不可逆），结构化配置（媒体生成/搜索服务/嵌入重排/provider 池/OpenAPI 服务/隐私路由）
经 _credential_free_json 剔除 api_key/api_keys/apiKeys/_oauthToken/localApiKey 等凭据后
进哈希。skill_manage_tool 是否挂载（enable_skill_manage 或 /learn 的 force_skill_manage）
以 skill_manage_mounted 折叠后进哈希：挂载是 build 期决策，缓存单元必须与之一致。活跃
Goal 同理（build 期挂载 complete_goal_tool 并强制 planning），但它是 wrapper 之外的会话状态，
由调用方以 has_active_goal 传入（读存储真值，不读 provider 注册表）。stdio MCP 服务器声明的 required_secrets
同理：它们在装配时烘进进程环境，密钥改动后须重建单元，其存储值的摘要由调用方以 stdio_secrets_digest 传入
（stdio_secrets.read_stdio_secrets_digest，读存储真值，各后端进程看到的一致）；HTTP 服务器按请求读密钥，不需要。排除
每 run 状态（kanban_current_task_id、quote）与全局静态配置（event_log_backend、
tail_budget_ratio）——前者会使缓存永不命中，后者不构成差异源。YOLO 启用时间戳
（yolo_mode_enabled_at）同样不进哈希：它只在运行时为 YOLO 超时计时，随每 turn 重应用的
安全配置生效，而无人值守目标触发器每次触发都会重写它，进哈希会让目标的每个回合都重建单元。
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from typing import TYPE_CHECKING

from pydantic import BaseModel

if TYPE_CHECKING:
    from app.ai_agents.general_agent.agent import GeneralAgent
    from app.core.types.business import ModelConfig

_CREDENTIAL_KEYS = frozenset(
    {
        # Provider/model configs (snake_case + camelCase variants).
        "api_key",
        "api_keys",
        "apiKey",
        "apiKeys",
        # OAuth tokens injected into provider configs by config_loader.
        "_oauthToken",
        "_oauthBaseUrl",
        # OpenAPI bridge AuthConfig credential fields.
        "bearer_token",
        "bearerToken",
        "password",
        "client_secret",
        "clientSecret",
        # Privacy routing local LLM credential (build_privacy_routing_config).
        "local_api_key",
        "localApiKey",
    }
)

# Transport-layer headers injected into model_kwargs at resolve time
# (platform-managed X-Sandbox-Id / X-Telemetry-Token, empty Authorization).
# Runtime authentication only — must not bust the POOLED cache.
_TRANSPORT_HEADER_KEYS = frozenset({"extra_headers"})

# YOLO enable-time stamp: read only at run time, from the security config re-applied every turn, to time a YOLO
# timeout. Entry points rewrite it (the unattended goal trigger on every run), so hashing it would rebuild the unit.
_YOLO_STAMP_KEYS = frozenset({"yolo_mode_enabled_at"})


def _stable_json(value: object, *, skip_keys: frozenset[str] | None = None, _seen: set[int] | None = None) -> object:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if _seen is None:
        _seen = set()
    obj_id = id(value)
    if obj_id in _seen:
        return "<circular>"
    _seen.add(obj_id)
    if isinstance(value, BaseModel):
        return _stable_json(value.model_dump(mode="json"), skip_keys=skip_keys, _seen=_seen)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _stable_json(dataclasses.asdict(value), skip_keys=skip_keys, _seen=_seen)
    if isinstance(value, dict):
        return {
            str(k): _stable_json(v, skip_keys=skip_keys, _seen=_seen)
            for k, v in sorted(value.items(), key=lambda item: item[0])
            if skip_keys is None or str(k) not in skip_keys
        }
    if isinstance(value, (list, tuple)):
        return [_stable_json(v, skip_keys=skip_keys, _seen=_seen) for v in value]
    return str(value)


def _credential_free_json(value: object) -> object:
    """Stable JSON with credential fields stripped at any nesting depth.

    Mirrors ``_model_sig``'s rule that keys must never enter the fingerprint,
    applied generically to structured configs (media generation, search service,
    embedding/reranker, provider pool, OpenAPI services) that carry api_key,
    bearer_token, password or client_secret. Key rotation and OAuth token refresh
    do not change build semantics, so credential changes must neither bust the
    POOLED cache nor leak into the hash.
    """
    return _stable_json(value, skip_keys=_CREDENTIAL_KEYS)


def _openapi_services_sig(value: object) -> object:
    """OpenAPI services fingerprint: strip the whole ``auth`` subtree.

    ``OpenAPIServiceConfig.auth`` (harness openapi_bridge/config.py) is runtime
    authentication only — it never shapes ``build_general_agent`` output (tool
    names/descriptions come from spec + selected_endpoints). Credential rotation
    or auth-type changes must therefore not bust the POOLED cache, while spec
    URL/content, base URL, endpoints and timeout changes must. Stripping the
    ``auth`` key wholesale covers every AuthConfig field (type, api_key,
    bearer_token, password, client_secret, headers, scopes) without leaking
    credential values or auth-method diffs into the hash.
    """
    services = value
    if not isinstance(services, list):
        return _credential_free_json(value)
    cleaned: list[object] = []
    for service in services:
        if not isinstance(service, dict):
            cleaned.append(_credential_free_json(service))
            continue
        cleaned.append(
            _stable_json(
                {k: v for k, v in service.items() if k != "auth"},
                skip_keys=_CREDENTIAL_KEYS,
            )
        )
    return cleaned


def _model_sig(model_cfg: ModelConfig | None) -> dict[str, object] | None:
    """Stable build signature for a model config.

    Only parameters solidified into ``build_general_agent`` output are kept:
    LLM wiring (base_url), harness spec model definition (custom_model_def,
    max_context_tokens), capability gates (supports_vision/video), credential
    pool dispatch strategy (frozen into ``CredentialPool`` at build time) and
    runtime knobs frozen into the LLM instance (temperature, model_kwargs).
    Credential values (api_key/api_keys) are excluded — key rotation does not
    change build semantics and credentials must never enter the hash — and
    model_kwargs is hashed through ``_stable_json`` plus transport-header
    stripping so that resolve-time X-Sandbox-Id/X-Telemetry-Token/Authorization
    headers never bust the cache.
    """
    if model_cfg is None:
        return None
    return {
        "model": model_cfg.model,
        "base_url": model_cfg.base_url,
        "max_context_tokens": model_cfg.max_context_tokens,
        "supports_vision": model_cfg.supports_vision,
        "supports_video": model_cfg.supports_video,
        "custom_model_def": _stable_json(model_cfg.custom_model_def),
        "model_kwargs": _stable_json(
            model_cfg.model_kwargs,
            skip_keys=_CREDENTIAL_KEYS | _TRANSPORT_HEADER_KEYS,
        ),
        "temperature": model_cfg.temperature,
        "credential_pool_strategy": model_cfg.credential_pool_strategy,
        "wire_protocol": model_cfg.wire_protocol,
    }


def _model_list_sig(
    model_cfgs: list[ModelConfig] | None,
) -> list[dict[str, object]] | None:
    if not model_cfgs:
        return None
    return [sig for cfg in model_cfgs if (sig := _model_sig(cfg)) is not None]


def _serialize_mcp_configs(agent_wrapper: GeneralAgent) -> list[dict[str, object]]:
    configs: list[dict[str, object]] = []
    for cfg in agent_wrapper.mcp_config or []:
        if isinstance(cfg, BaseModel):
            dumped = cfg.model_dump(mode="json")
            if isinstance(dumped, dict):
                configs.append({str(k): _stable_json(v) for k, v in sorted(dumped.items())})
    configs.sort(key=lambda item: str(item.get("name", "")))
    return configs


def _skill_content_hashes(skill_ids: list[str]) -> dict[str, str]:
    from app.services.skills.write_orchestrator import skill_content_hashes_for_ids

    return skill_content_hashes_for_ids(skill_ids)


def compute_execution_fingerprint(
    agent_wrapper: GeneralAgent, *, has_active_goal: bool = False, stdio_secrets_digest: str = ""
) -> str:
    """Hash wrapper-level inputs that affect ``build_general_agent`` output.

    ``has_active_goal`` is chat state the wrapper does not carry; callers read it from storage
    (``GoalRegistry.has_active_goal``) so every call site agrees on the key. ``stdio_secrets_digest`` is stored state
    the wrapper does not carry either: the secrets its stdio MCP servers are launched with
    (``read_stdio_secrets_digest``).
    """
    from app.core.skills.config_version import get_skill_config_version
    from app.server.stack_epoch import read_stack_epoch
    from app.services.org_model_policy.revision import get_org_model_policy_revision

    stack_epoch = read_stack_epoch()
    harness_fp = stack_epoch["harness_fingerprint"] if stack_epoch else ""

    payload: dict[str, object] = {
        "agent_id": agent_wrapper.agent_id or "default",
        "model_cfg": _model_sig(agent_wrapper.model_cfg),
        "fallback_model_cfg": _model_sig(agent_wrapper.fallback_model_cfg),
        "lite_model_cfg": _model_sig(agent_wrapper.lite_model_cfg),
        "safety_fallback_model_cfg": _model_sig(agent_wrapper.safety_fallback_model_cfg),
        "fallback_lite_model_cfg": _model_sig(agent_wrapper.fallback_lite_model_cfg),
        "light_model_cfg": _model_sig(agent_wrapper.light_model_cfg),
        "vision_fallback_model_cfg": _model_sig(agent_wrapper.vision_fallback_model_cfg),
        "vision_fallback_model_cfgs": _model_list_sig(agent_wrapper.vision_fallback_model_cfgs),
        "video_fallback_model_cfgs": _model_list_sig(agent_wrapper.video_fallback_model_cfgs),
        "prompt_mode": agent_wrapper.prompt_mode,
        "engine_params": _stable_json(agent_wrapper.engine_params),
        "skill_config_version": get_skill_config_version(),
        "harness_fingerprint": harness_fp,
        "skill_ids": sorted(agent_wrapper.skill_ids or []),
        "skill_content_hashes": _skill_content_hashes(agent_wrapper.skill_ids or []),
        "skill_configs": _stable_json(agent_wrapper.skill_configs),
        "subagent_ids": sorted(agent_wrapper.subagent_ids or []),
        "mcp_servers": _serialize_mcp_configs(agent_wrapper),
        "stdio_secrets_digest": stdio_secrets_digest,
        "openapi_services": _openapi_services_sig(agent_wrapper.openapi_services),
        "external_agents": _credential_free_json(agent_wrapper.external_agents_config),
        "user_instructions": agent_wrapper.user_instructions or "",
        "max_iterations": agent_wrapper.max_iterations,
        "locale": agent_wrapper.locale,
        "channel_name": agent_wrapper.channel_name,
        # The skill backend is built for one credential track; a pooled unit must not serve the other.
        "credential_track": agent_wrapper.credential_track.value,
        "enable_web_search": agent_wrapper.enable_web_search,
        "enable_browser": agent_wrapper.enable_browser,
        "browser_source": getattr(agent_wrapper, "browser_source", None),
        "dialog_policy": getattr(agent_wrapper, "dialog_policy", None),
        "session_recording": getattr(agent_wrapper, "session_recording", None),
        "enable_computer_use": agent_wrapper.enable_computer_use,
        "file_access_mode": agent_wrapper.file_access_mode.value,
        "enable_shell_tools": agent_wrapper.enable_shell_tools,
        "enable_memory": agent_wrapper.enable_memory,
        "enable_memory_auto_extraction": agent_wrapper.enable_memory_auto_extraction,
        "memory_extraction_preset": agent_wrapper.memory_extraction_preset,
        "memory_decay_profile": agent_wrapper.memory_decay_profile,
        "memory_require_confirmation": agent_wrapper.memory_require_confirmation,
        "memory_policy": _stable_json(agent_wrapper.memory_policy),
        "memory_recall_mode": agent_wrapper.memory_recall_mode.value,
        "enable_conversation_search": agent_wrapper.enable_conversation_search,
        "enable_advanced_retrieval": agent_wrapper.enable_advanced_retrieval,
        "embedding_config": _credential_free_json(agent_wrapper.embedding_config),
        "reranker_config": _credential_free_json(agent_wrapper.reranker_config),
        "incognito_mode": agent_wrapper.incognito_mode,
        "enable_wiki": agent_wrapper.enable_wiki,
        "enable_kanban": agent_wrapper.enable_kanban,
        "kanban_tool_mode": agent_wrapper.kanban_tool_mode,
        "kanban_default_board_id": agent_wrapper.kanban_default_board_id,
        "enable_cron_eager": agent_wrapper.enable_cron_eager,
        "enable_planning": agent_wrapper.enable_planning,
        "enable_external_cli": agent_wrapper.enable_external_cli,
        "enable_structured_clarify": agent_wrapper.enable_structured_clarify,
        "enable_skill_market": agent_wrapper.enable_skill_market,
        "skill_manage_mounted": agent_wrapper.skill_manage_mounted,
        "unattended_mode": agent_wrapper.unattended_mode,
        "declared_capabilities": list(agent_wrapper.declared_capabilities),
        "declared_allowed_roots": list(agent_wrapper.declared_allowed_roots),
        "fetch_raw_webpage": agent_wrapper.fetch_raw_webpage,
        "auto_restore_domains": _stable_json(agent_wrapper.auto_restore_domains),
        "search_service_cfg": _credential_free_json(agent_wrapper.search_service_cfg),
        "image_generation_params": _credential_free_json(agent_wrapper.image_generation_params),
        "video_generation_params": _credential_free_json(agent_wrapper.video_generation_params),
        "tts_params": _credential_free_json(agent_wrapper.tts_params),
        # Security policy must bust POOLED cache when YOLO/HITL or permissions change; the YOLO stamp is run-time only.
        "security_config_raw": _stable_json(agent_wrapper.security_config_raw, skip_keys=_YOLO_STAMP_KEYS),
        "agent_security_raw": _stable_json(agent_wrapper.agent_security_raw, skip_keys=_YOLO_STAMP_KEYS),
        "code_execution_allow_network": agent_wrapper.code_execution_allow_network,
        "notify_targets": _stable_json(agent_wrapper.notify_targets),
        "providers_dict": _credential_free_json(agent_wrapper.providers_dict),
        "privacy_routing_raw": _credential_free_json(agent_wrapper.privacy_routing_raw),
        "jit_subagents": _stable_json(agent_wrapper.jit_subagents),
        # Org model policy revision busts POOLED cache after CP sandbox sync.
        "org_model_policy_revision": get_org_model_policy_revision(),
        # An active goal mounts complete_goal_tool and planning at build time.
        "has_active_goal": has_active_goal,
    }

    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def build_execution_scope_key(chat_id: str | None, agent_id: str | None) -> str | None:
    if not chat_id or not chat_id.strip():
        return None
    return f"{chat_id.strip()}:{agent_id or 'default'}"
