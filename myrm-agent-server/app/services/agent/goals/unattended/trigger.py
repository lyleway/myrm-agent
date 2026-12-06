"""Trigger unattended headless agent streams for goal continuation.

[INPUT] streaming, turn_lease (session claim + cancel token), gateway (busy / draining), estop, goal_registry (the turn's goal provider), failure, config_loader, ChatService, profile_resolver, tool_mount, runtime_context, privacy_settings
[OUTPUT] GoalStreamAgentContext, trigger_goal_stream*
[POS] Headless goal continuation (dequeue / WAIT resume / loop restart) with chat-bound profile. The turn
runs under a server turn lease, taken before its agent is built, so a pause, the chat Stop button and the
emergency stop reach it. The turn that ended the goal may still hold the session when the start is scheduled, so
the start first waits for the session, bounded and only while the goal stays ACTIVE. The turn also holds the
session's goal provider for as long as it runs, as a chat turn does, so its agent mounts the goal tools and its
goal callbacks are wired.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from myrm_agent_harness.agent.goals.types import GoalStatus
from myrm_agent_harness.agent.security.guards.estop import check_estop

from app.services.agent.goals.unattended.failure import handle_unattended_goal_stream_failure

if TYPE_CHECKING:
    from myrm_agent_harness.agent.goals.types import Goal

logger = logging.getLogger(__name__)

_running_goal_tasks: set[asyncio.Task[None]] = set()

# A start whose session is still held waits for it this long. The turn that ends a goal schedules the next start at
# its last verdict and keeps the session through its wind-down (memory flush, session hooks), so the session is free
# a moment later; a message that holds it longer carries the goal on itself.
_START_WAIT_SECONDS = 30.0
_START_POLL_SECONDS = 0.5


def _not_started(goal_id: str, context: str, reason: str, *, level: int = logging.INFO) -> bool:
    """Log why a start is given up and answer False: the session is not to be taken."""
    logger.log(level, "Goal %s: %s not started: %s", goal_id, context, reason)
    return False


async def _wait_for_free_session(session_id: str, goal_id: str, context: str) -> bool:
    """Wait, bounded, for the turn holding the session to give it back; True once the session is free to take.

    False, with the reason logged, when the start is given up. A draining app, the emergency stop and a goal that is no
    longer ACTIVE (a pause, or the turn that held the session ended it) are decisions, logged at INFO. A session that
    stayed held for the whole wait leaves an ACTIVE goal that nothing runs, so that one is logged at WARNING. The
    caller takes the session right after a True, with no await in between, so nothing can take it first.
    """
    from app.services.agent.gateway import get_agent_gateway
    from app.services.agent.goals.goal_registry import GoalRegistry

    gateway = get_agent_gateway()
    if not gateway.is_session_active(session_id):
        return True
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _START_WAIT_SECONDS
    while loop.time() < deadline:
        await asyncio.sleep(_START_POLL_SECONDS)
        if gateway.is_draining:
            return _not_started(goal_id, context, "the app is draining")
        if check_estop() is not None:
            return _not_started(goal_id, context, "the emergency stop is on")
        goal = await GoalRegistry.resolve_provider(session_id).get_goal(goal_id)
        if goal is None or goal.status is not GoalStatus.ACTIVE:
            return _not_started(goal_id, context, "the goal is no longer active")
        if not gateway.is_session_active(session_id):
            return True
    return _not_started(goal_id, context, f"the session stayed held for {_START_WAIT_SECONDS:g}s", level=logging.WARNING)


@dataclass(frozen=True, slots=True)
class GoalStreamAgentContext:
    """Profile fields needed for unattended goal continuation streams."""

    agent_id: str | None = None
    user_instructions: str | None = None
    subagent_ids: list[str] | None = None
    agent_skill_ids: list[str] | None = None
    enabled_builtin_tools: list[str] | None = None
    agent_security_raw: dict[str, object] | None = None


async def _resolve_goal_stream_agent_context(
    session_id: str,
) -> GoalStreamAgentContext:
    """Load chat-bound agent profile for unattended goal continuation."""
    from app.services.agent.profile.profile_resolver import get_agent_profile_resolver
    from app.services.chat.chat_service import ChatService

    try:
        chat = await ChatService.get_chat_metadata(session_id)
    except Exception:
        logger.warning(
            "Failed to load chat metadata for goal stream session %s",
            session_id,
            exc_info=True,
        )
        return GoalStreamAgentContext()

    if chat is None or not chat.agent_id:
        return GoalStreamAgentContext()

    agent_id = chat.agent_id
    try:
        profile = await get_agent_profile_resolver().resolve(agent_id)
    except Exception:
        logger.warning(
            "Failed to resolve agent profile for goal stream session %s agent %s",
            session_id,
            agent_id,
            exc_info=True,
        )
        return GoalStreamAgentContext(agent_id=agent_id)

    if profile is None:
        return GoalStreamAgentContext(agent_id=agent_id)

    subagent_ids = list(profile.subagent_ids) if profile.subagent_ids else None
    user_instructions = profile.system_prompt

    if profile.agent_type == "team":
        from app.ai_agents.team_protocol import build_leader_protocol_prompt

        leader_protocol = await build_leader_protocol_prompt(
            subagent_ids or [],
            leader_id=agent_id,
            dynamic_discovery=True,
        )
        user_instructions = f"{user_instructions}\n\n{leader_protocol}" if user_instructions else leader_protocol

    return GoalStreamAgentContext(
        agent_id=agent_id,
        user_instructions=user_instructions,
        subagent_ids=subagent_ids,
        agent_skill_ids=list(profile.skill_ids) if profile.skill_ids else None,
        enabled_builtin_tools=list(profile.enabled_builtin_tools),
        agent_security_raw=profile.security_overrides,
    )


async def trigger_goal_stream(
    session_id: str,
    goal: Goal,
    *,
    context: str = "goal stream",
) -> None:
    """Start the unattended turn that carries a goal on; the turn runs in a background task.

    Loads full user config (model, search, security) and runs as unattended. The turn takes the session and the
    session's goal provider for as long as it runs and gives both back however it ends. A session still held by the
    turn that ended the goal is waited for, bounded, inside that task, so callers never block on it.
    """
    from app.ai_agents import GeneralAgentParams
    from app.core.channel_bridge.config_loader import load_user_configs
    from app.core.channel_bridge.config_parsers import (
        extract_embedding_config,
        extract_fallback_model_configs,
        resolve_chat_fallback_chains_from_providers,
        resolve_vision_fallback_chain_for_agent,
        verify_search_service_available,
    )
    from app.core.channel_bridge.model_resolver import (
        enrich_model_capabilities,
        enrich_model_context_window,
        resolve_model_config,
    )
    from app.core.security.privacy_settings import privacy_agent_params
    from app.services.agent.gateway import AgentBusyError, AgentDrainingError
    from app.services.agent.streaming import ai_agent_service_stream
    from app.services.agent.turn_lease import server_turn_lease

    logger.info(
        "trigger_goal_stream: starting stream for goal %s (%s)",
        goal.goal_id,
        goal.objective[:60],
    )

    # Arm unattended task safety airbag (zero-copy shadow snapshot baseline)
    try:
        from pathlib import Path

        from app.config.settings import settings
        from app.services.checkpoint.task_airbag_service import get_task_airbag_service

        ws_dir = str(Path(settings.project_dir).expanduser().resolve())
        await get_task_airbag_service().arm_airbag(goal.goal_id, ws_dir, session_id=session_id)
    except Exception as exc:
        logger.warning("Failed to automatically arm safety airbag for goal %s: %s", goal.goal_id, exc)

    user_cfgs = await load_user_configs()
    model_cfg = resolve_model_config(user_cfgs.providers_dict)
    model_cfg = enrich_model_capabilities(model_cfg, user_cfgs.providers_dict)
    model_cfg = enrich_model_context_window(model_cfg, user_cfgs.providers_dict)
    fallback_model_cfg, fallback_lite_model_cfg = extract_fallback_model_configs(user_cfgs.providers_dict)
    fallback_model_cfgs_list, fallback_lite_model_cfgs_list = resolve_chat_fallback_chains_from_providers(
        user_cfgs.providers_dict,
        require_tool_calling=True,
    )
    fallback_model_cfgs = fallback_model_cfgs_list or None
    fallback_lite_model_cfgs = fallback_lite_model_cfgs_list or None
    if fallback_model_cfgs and fallback_model_cfg is None:
        fallback_model_cfg = fallback_model_cfgs[0]
    if fallback_lite_model_cfgs and fallback_lite_model_cfg is None:
        fallback_lite_model_cfg = fallback_lite_model_cfgs[0]
    vision_fallback_model_cfg, vision_fallback_model_cfgs = resolve_vision_fallback_chain_for_agent(
        user_cfgs.providers_dict,
        main_model_cfg=model_cfg if model_cfg.supports_vision else None,
    )
    embedding_cfg = extract_embedding_config(user_cfgs.retrieval_dict)

    from myrm_agent_harness.toolkits.retriever.embedding.factory import EmbeddingConfig

    GeneralAgentParams.model_rebuild(_types_namespace={"EmbeddingConfig": EmbeddingConfig})

    # A copy: the loader hands every reader the same cached dict, which the grant below must not leak into.
    security_config_raw = dict(user_cfgs.security_config_dict or {})
    if not security_config_raw.get("yolo_mode_enabled", False):
        security_config_raw["yolo_mode_enabled"] = True
        security_config_raw["yolo_mode_enabled_at"] = time.time()
        security_config_raw["yolo_mode_timeout"] = None

    from app.core.agent.tool_description_locale import resolve_agent_params_locale
    from app.core.memory.proactive.settings import resolve_memory_enabled
    from app.services.agent.profile.profile_resolver import (
        DEFAULT_ENABLED_BUILTIN_TOOLS,
        resolve_builtin_tool_flags,
    )
    from app.services.agent.resolve_enable_web_fetch import resolve_enable_web_fetch
    from app.services.agent.tool_mount import ExecutionSurface, resolve_agent_mount

    memory_settings = user_cfgs.personal_settings_dict or {}

    agent_ctx = await _resolve_goal_stream_agent_context(session_id)

    enabled_builtin_tools: list[str] = list(agent_ctx.enabled_builtin_tools or DEFAULT_ENABLED_BUILTIN_TOOLS)
    tool_flags = resolve_agent_mount(
        ExecutionSurface.WEB_CHAT,
        resolve_builtin_tool_flags(enabled_builtin_tools),
    )

    params = GeneralAgentParams(
        query=goal.objective,
        chat_id=session_id,
        agent_id=agent_ctx.agent_id,
        user_instructions=agent_ctx.user_instructions,
        agent_skill_ids=agent_ctx.agent_skill_ids or [],
        subagent_ids=agent_ctx.subagent_ids,
        model_cfg=model_cfg,
        fallback_model_cfg=fallback_model_cfg,
        fallback_model_cfgs=fallback_model_cfgs,
        fallback_lite_model_cfg=fallback_lite_model_cfg,
        fallback_lite_model_cfgs=fallback_lite_model_cfgs,
        vision_fallback_model_cfg=vision_fallback_model_cfg,
        vision_fallback_model_cfgs=vision_fallback_model_cfgs or None,
        search_service_cfg=user_cfgs.search_cfg,
        embedding_config=embedding_cfg,
        security_config_raw=security_config_raw,
        agent_security_raw=agent_ctx.agent_security_raw,
        unattended_mode=True,
        enable_memory=resolve_memory_enabled(memory_settings),
        enable_web_search=user_cfgs.search_is_user_configured and await verify_search_service_available(user_cfgs.search_cfg),
        enable_web_fetch=resolve_enable_web_fetch(agent_ctx.agent_security_raw),
        web_search_profile_enabled="web_search" in enabled_builtin_tools,
        search_is_user_configured=user_cfgs.search_is_user_configured,
        **tool_flags,
        locale=resolve_agent_params_locale(
            personal_settings=memory_settings,
            channel="goal_stream",
        ),
        **privacy_agent_params(memory_settings),
    )

    from app.ai_agents.event_log_injector import (
        inject_event_log_config,
        sanitize_channel_event_log_session_id,
    )

    goal_event_log_sid = sanitize_channel_event_log_session_id(
        session_id,
        default_prefix="goal",
    )
    inject_event_log_config(params, session_id_override=goal_event_log_sid)

    async def _run_stream() -> None:
        turn_id = f"goal-turn-{uuid.uuid4().hex}"
        try:
            from app.services.agent.execution_cache.types import ExecutionMode
            from app.services.agent.goals.goal_registry import GoalRegistry
            from app.services.agent.runtime_context import build_agent_runtime_context

            if not await _wait_for_free_session(session_id, goal.goal_id, context):
                return

            # The lease is taken before the agent is built, as a chat turn takes its session, so a pause, the chat
            # Stop button and the emergency stop find this turn from the start. A turn that took the session first
            # (a message, or an earlier start of this goal) carries the goal on. The provider is registered inside
            # the lease and given back before it: a start that lost the session registers nothing, and the message
            # that takes the session next finds the registry clean.
            async with (
                server_turn_lease(session_id, turn_id) as cancel_token,
                GoalRegistry.turn_provider(session_id) as goal_provider,
            ):
                extra_context = await build_agent_runtime_context(
                    execution_mode=ExecutionMode.POOLED,
                    base={"goal_provider": goal_provider},
                )
                async for _ in ai_agent_service_stream(params, cancel_token=cancel_token, extra_context=extra_context):
                    pass
        except (AgentBusyError, AgentDrainingError) as exc:
            logger.info("Goal %s: %s not started: %s", goal.goal_id, context, exc)
        except Exception as e:
            logger.error(
                "Background goal stream failed for goal %s: %s",
                goal.goal_id,
                e,
                exc_info=True,
            )
            await handle_unattended_goal_stream_failure(session_id, goal.goal_id, context=context)
        finally:
            _running_goal_tasks.discard(task)

    task = asyncio.create_task(_run_stream())
    _running_goal_tasks.add(task)


async def trigger_goal_stream_with_failure_policy(
    session_id: str,
    goal: Goal,
    *,
    context: str = "goal stream",
) -> bool:
    """Trigger the unattended turn; a start that fails leaves the goal for review. False when it failed to start."""
    try:
        await trigger_goal_stream(session_id, goal, context=context)
        return True
    except Exception as exc:
        logger.error(
            "Failed to trigger %s for goal %s: %s",
            context,
            goal.goal_id,
            exc,
            exc_info=True,
        )
        await handle_unattended_goal_stream_failure(session_id, goal.goal_id, context=context)
        return False
