"""Channel preamble agent assembly: params, factory, resume gate, credentials.

[INPUT]
types (POS: preamble 数据结构)
app.ai_agents.agents::AgentFactory (POS: GeneralAgent 工厂)
app.services.agent.session_credential_assembler (POS: 会话凭证装配)
app.channels.routing.identity_scope::TurnMemoryScope (POS: 渠道 turn 记忆 compartment 解析)
app.core.security.privacy_settings::privacy_agent_params (POS: 持久化隐私开关 → agent 隐私参数)
context_document::attach_context_document (POS: 渠道随 turn 附带的参考文档并入本轮 query)
replay_notice::attach_replay_notice (POS: 重启后重放的消息并入本轮 query 的重放提示)

[OUTPUT]
build_channel_execution_agent(): 返回 ChannelAgentBuildOutcome（成功 result / 早退 early_reply）；resume 认领审批键后装配失败会重开该键；智能体的技能门禁与本回合凭证都按同一条凭证轨道（调用方传入，默认个人轨道）装配；非 resume turn 的 query_input 在用户文本后附带渠道的参考文档，以及重启后重放消息的重放提示（`params.query` 都不含）。

[POS]
preamble 子模块：从已解析配置到可运行 Agent 实例的最后一步。
"""

from __future__ import annotations

import logging

from langgraph.types import Command
from myrm_agent_harness.agent.middlewares.approval.scheduler import (
    ApprovalTimeoutScheduler,
)
from myrm_agent_harness.agent.security import CredentialTrack
from myrm_agent_harness.toolkits.retriever.embedding.factory import EmbeddingConfig

from app.ai_agents.agents import AgentFactory, GeneralAgentParams
from app.channels.i18n import get_text, resolve_message_locale
from app.channels.routing.identity_scope import TurnMemoryScope
from app.channels.routing.pending_approvals import METADATA_APPROVAL_TIMED_OUT_KEY
from app.channels.types import InboundMessage, ProgressUpdate
from app.core.channel_bridge.config_loader import UserConfigs
from app.core.channel_bridge.config_parsers import verify_search_service_available
from app.core.security.privacy_settings import privacy_agent_params
from app.core.types import MCPServerConfig
from app.core.types.business import ModelConfig
from app.services.agent.profile.profile_resolver import ResolvedAgentProfile

from ..execute_errors import build_early_failure_reply
from ..helpers import _extract_code_exec_network, _resolve_inbound_memory_identity
from .context_document import attach_context_document
from .replay_notice import attach_replay_notice
from .types import (
    ChannelAgentBuildOutcome,
    ChannelAgentBuildResult,
    build_security_overlay,
)

logger = logging.getLogger(__name__)


async def build_channel_execution_agent(
    msg: InboundMessage,
    *,
    query: str | list[dict[str, object]],
    is_resume: bool,
    configs: UserConfigs,
    memory_settings: dict[str, object],
    embedding_cfg: EmbeddingConfig | None,
    mcp_configs: list[MCPServerConfig] | None,
    lite_model_cfg: ModelConfig | None,
    fallback_model_cfg: ModelConfig | None,
    fallback_lite_model_cfg: ModelConfig | None,
    vision_fallback_model_cfg: ModelConfig | None,
    user_instructions: str,
    chat_id: str,
    session_key: str,
    resolved_agent_id: str | None,
    resolved_profile: ResolvedAgentProfile | None,
    agent_skill_ids: list[str],
    agent_subagent_ids: list[str] | None,
    agent_max_iterations: int | None,
    agent_engine_params: dict[str, object] | None,
    enabled_builtin_tools: list[str],
    auto_restore_domains: list[str],
    memory_decay_profile: str | None,
    memory_extraction_preset: str | None = None,
    memory_scope: TurnMemoryScope,
    credential_track: CredentialTrack = CredentialTrack.PERSONAL,
) -> ChannelAgentBuildOutcome:
    from app.core.memory.proactive.settings import (
        resolve_conversation_search_enabled,
        resolve_memory_enabled,
    )
    from app.services.agent.profile.profile_resolver import resolve_builtin_tool_flags
    from app.services.agent.tool_mount import ExecutionSurface, resolve_agent_mount

    user_timezone = str(memory_settings.get("timezone", "")) or None
    memory_identity = _resolve_inbound_memory_identity(
        msg,
        fallback_chat_id=chat_id,
        fallback_task_id=session_key,
    )
    memory_shared_context_ids: list[str] = []
    try:
        from app.services.memory.shared_context.shared_context import resolve_shared_context_ids

        memory_shared_context_ids = await resolve_shared_context_ids(
            agent_id=resolved_agent_id,
            channel_id=memory_identity.channel_id,
            conversation_id=memory_identity.conversation_id,
            task_id=memory_identity.task_id,
        )
    except Exception as e:
        logger.warning(
            "Failed to resolve shared memory contexts for channel message: %s",
            e,
        )

    if resolved_profile and resolved_profile.model:
        from app.core.channel_bridge.model_resolver import (
            enrich_model_context_window,
            resolve_model_config,
        )

        agent_model_cfg = resolve_model_config(
            configs.providers_dict,
            model_override=resolved_profile.model,
        )
        agent_model_cfg = enrich_model_context_window(agent_model_cfg, configs.providers_dict)
    else:
        agent_model_cfg = configs.model_cfg

    from app.core.channel_bridge.config_parsers import (
        resolve_chat_fallback_chains_from_providers,
        resolve_vision_fallback_chain_for_agent,
    )

    fallback_model_cfgs_list, fallback_lite_model_cfgs_list = resolve_chat_fallback_chains_from_providers(
        configs.providers_dict,
        require_tool_calling=True,
    )
    fallback_model_cfgs = fallback_model_cfgs_list or None
    fallback_lite_model_cfgs = fallback_lite_model_cfgs_list or None
    if fallback_model_cfgs and fallback_model_cfg is None:
        fallback_model_cfg = fallback_model_cfgs[0]
    if fallback_lite_model_cfgs and fallback_lite_model_cfg is None:
        fallback_lite_model_cfg = fallback_lite_model_cfgs[0]

    vision_fallback_model_cfg, vision_fallback_model_cfgs = resolve_vision_fallback_chain_for_agent(
        configs.providers_dict,
        primary_override=vision_fallback_model_cfg,
        main_model_cfg=agent_model_cfg if agent_model_cfg.supports_vision else None,
    )

    pre_events: tuple[ProgressUpdate, ...] = ()
    if not is_resume and isinstance(query, list):
        supports_vision = getattr(agent_model_cfg, "supports_vision", False)
        if not supports_vision and vision_fallback_model_cfg is not None:
            pre_events = (ProgressUpdate(label=get_text(msg, "analyzing_image")),)
            from app.core.utils.chat_utils import preprocess_inbound_multimodal_query

            query = await preprocess_inbound_multimodal_query(
                query,
                model_cfg=agent_model_cfg,
                vision_fallback_model_cfg=vision_fallback_model_cfg,
                vision_fallback_model_cfgs=vision_fallback_model_cfgs,
                meta={
                    "message_id": msg.message_id,
                    "chat_id": chat_id,
                },
            )

    working_mcp_configs = mcp_configs
    if working_mcp_configs and resolved_profile:
        from app.services.agent.params.mcp_selection import apply_agent_mcp_selection

        working_mcp_configs = apply_agent_mcp_selection(
            working_mcp_configs,
            mcp_ids=resolved_profile.mcp_ids or None,
            mcp_tool_selections=resolved_profile.mcp_tool_selections or None,
        )

    agent_wants_search = "web_search" in enabled_builtin_tools
    search_available = (
        agent_wants_search and configs.search_is_user_configured and await verify_search_service_available(configs.search_cfg)
    )
    if agent_wants_search and not search_available:
        search_failure = "search_not_configured" if not configs.search_is_user_configured else "search_unreachable"
        return ChannelAgentBuildOutcome(
            early_reply=build_early_failure_reply(msg, get_text(msg, search_failure), search_failure),
        )

    from app.ai_agents.general_agent.context import (
        set_current_agent_id,
        set_current_chat_id,
        set_current_turn_id,
    )

    turn_id = str(msg.metadata.get("turn_id") or msg.message_id or "unknown")
    set_current_turn_id(turn_id)
    set_current_chat_id(chat_id)
    set_current_agent_id(resolved_agent_id or "default")

    from app.core.channel_bridge.executor_helpers import extract_external_agents
    from app.services.agent.resolve_enable_web_fetch import resolve_enable_web_fetch

    agent_security_raw = (
        {str(k): v for k, v in resolved_profile.security_overrides.items()}
        if resolved_profile and resolved_profile.security_overrides
        else None
    )
    security_overlay = build_security_overlay(msg.metadata, query)

    params = GeneralAgentParams(
        query=query,
        model_cfg=agent_model_cfg,
        fallback_model_cfg=fallback_model_cfg,
        fallback_model_cfgs=fallback_model_cfgs,
        lite_model_cfg=lite_model_cfg,
        fallback_lite_model_cfg=fallback_lite_model_cfg,
        fallback_lite_model_cfgs=fallback_lite_model_cfgs,
        vision_fallback_model_cfg=vision_fallback_model_cfg,
        vision_fallback_model_cfgs=vision_fallback_model_cfgs or None,
        search_service_cfg=configs.search_cfg,
        mcp_cfg=working_mcp_configs or None,
        user_instructions=user_instructions,
        chat_id=chat_id,
        agent_id=resolved_agent_id,
        embedding_config=embedding_cfg,
        enable_memory=resolve_memory_enabled(memory_settings),
        agent_skill_ids=agent_skill_ids,
        subagent_ids=agent_subagent_ids,
        fetch_raw_webpage=bool(memory_settings.get("fetchRawWebpage")),
        enable_web_search=search_available,
        enable_web_fetch=resolve_enable_web_fetch(agent_security_raw),
        **resolve_agent_mount(
            ExecutionSurface.CHANNEL,
            resolve_builtin_tool_flags(enabled_builtin_tools),
        ),
        auto_restore_domains=auto_restore_domains,
        memory_require_confirmation=bool(memory_settings.get("memoryRequireConfirmation", True)),
        enable_memory_auto_extraction=bool(memory_settings.get("enableMemoryAutoExtraction")),
        enable_conversation_search=resolve_conversation_search_enabled(memory_settings) and not memory_scope.is_compartment,
        security_config_raw=security_overlay.apply(configs.security_config_dict),
        security_overlay=security_overlay,
        agent_security_raw=agent_security_raw,
        memory_policy=memory_scope.policy,
        memory_decay_profile=memory_decay_profile,
        memory_extraction_preset=memory_extraction_preset,
        engine_params=agent_engine_params,
        max_iterations=agent_max_iterations,
        channel_name=msg.channel,
        credential_track=credential_track,
        memory_channel_id=memory_identity.channel_id,
        memory_conversation_id=memory_identity.conversation_id,
        memory_task_id=memory_identity.task_id,
        memory_shared_context_ids=memory_shared_context_ids,
        memory_extra_namespaces=list(memory_scope.extra_namespaces),
        timezone=user_timezone,
        external_agents_config=extract_external_agents(configs.external_agents_dict),
        code_execution_allow_network=_extract_code_exec_network(memory_settings),
        **privacy_agent_params(memory_settings),
        notify_targets=(resolved_profile.notify_targets if resolved_profile else ()),
        force_skill_manage=security_overlay.learn_authoring,
        locale=resolve_message_locale(msg),
    )

    from app.ai_agents.event_log_injector import (
        inject_event_log_config,
        sanitize_channel_event_log_session_id,
    )

    channel_event_log_sid = sanitize_channel_event_log_session_id(
        chat_id,
        default_prefix=f"channel_{msg.channel}",
    )
    inject_event_log_config(params, session_id_override=channel_event_log_sid)

    approval_peer = msg.chat_id or msg.sender_id
    approval_key = f"{msg.channel}:{approval_peer}"
    # The timeout claims the request itself before it resumes the run; a person's answer claims it here.
    if is_resume and not msg.metadata.get(METADATA_APPROVAL_TIMED_OUT_KEY):
        if not ApprovalTimeoutScheduler.get().resolve_if_first(approval_key):
            logger.warning(
                "Channel resume rejected (already resolved): key=%s",
                approval_key,
            )
            return ChannelAgentBuildOutcome(
                early_reply=msg.get_or_create_correlation_context().create_reply(
                    content=get_text(msg, "approval_already_handled"),
                ),
            )

    query_input: str | list[dict[str, object]] | Command[object]
    if is_resume:
        query_input = Command(resume=msg.resume_value)
    else:
        # Only the live turn shows the reference document and the replay note; ``params.query`` and the persisted history
        # stay the user's text.
        query_input = attach_replay_notice(await attach_context_document(query, msg, chat_id=chat_id), msg)

    from myrm_agent_harness.core.security.types import user_credentials_ctx

    from app.services.agent.session_credential_assembler import (
        assemble_session_credentials,
    )

    try:
        agent = AgentFactory.create_general_agent(params)
        agent.approval_session_key = approval_key
        credentials_list = await assemble_session_credentials(
            oauth_credentials_dict=configs.oauth_credentials_dict,
            providers_dict=configs.providers_dict,
            channel=msg.channel,
            credential_track=credential_track,
        )
    except BaseException:
        # resolve_if_first consumed the answer slot; reopen it so the user's retry is not refused as already resolved.
        if is_resume:
            ApprovalTimeoutScheduler.get().reopen(approval_key)
        raise
    token_ctx = user_credentials_ctx.set(credentials_list)
    return ChannelAgentBuildOutcome(
        result=ChannelAgentBuildResult(
            agent=agent,
            token_ctx=token_ctx,
            query_input=query_input,
            params=params,
        ),
        pre_events=pre_events,
    )
