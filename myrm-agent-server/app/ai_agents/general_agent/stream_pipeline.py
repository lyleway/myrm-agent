"""Stream Pipeline for GeneralAgent.

[INPUT]
- app.core.utils.delivery_provenance::resolve_general_agent_pipeline_labels, apply_general_agent_pipeline_banner (POS: Human ingress banner (not for the browser chat) + structured log labels keyed by channel_name.)
- app.ai_agents.general_agent.forced_delegate::stream_forced_delegate (POS: 指定外部 Agent 的直连委托：安全闸门、可用性检查、失败指引)
- app.services.checkpoint.snapshot_service::get_snapshot_interceptor (POS: Server-layer snapshot interceptor. Takes one restore point per (workspace, turn): at the start of the turn (``begin_turn``) or at the turn's first action (``before_action``).)
- app.services.agent.approval_payload::event_awaits_answer (POS: Whether a stream event leaves its turn waiting on the user's answer; such a run parks its unit for the resume.)
- app.services.agent.execution_cache::hand_back_pooled_unit (POS: Returns a pooled run's unit to the cache: session write-back and the run's end mark.)

[OUTPUT]
- execute_stream_pipeline: Primary LangGraph execution loop for streamed general agent runs; starts the turn's workspace snapshot just before the agent run.
- POOLED path: execution_cache acquire/apply + guard_turn per chat scope; a resume (``Command`` query) takes the unit its turn parked in; the run's unit goes back to the cache before the guard opens.
"""

import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
from pathlib import Path
from typing import TYPE_CHECKING, cast
from uuid import uuid4

from langgraph.types import Command

from app.ai_agents.general_agent.forced_delegate import stream_forced_delegate
from app.core.utils.delivery_provenance import (
    apply_general_agent_pipeline_banner,
    resolve_general_agent_pipeline_labels,
)

if TYPE_CHECKING:
    from langchain_core.messages import BaseMessage
    from myrm_agent_harness.agent.goals.protocols import GoalProvider
    from myrm_agent_harness.utils.chat_utils import ChatHistoryReq
    from myrm_agent_harness.utils.runtime.cancellation import CancellationToken
    from myrm_agent_harness.utils.runtime.steering import SteeringToken

    from app.ai_agents.general_agent.agent import GeneralAgent

logger = logging.getLogger(__name__)


def _begin_snapshot_turn(agent_wrapper: "GeneralAgent", chat_id: str, message_id: str) -> None:
    """Start the turn's workspace snapshot, so it runs while the model's first request is in flight.

    The workspace is the root the agent's executor is bound to (``factory.runtime.build_sandbox_runtime``), as the
    text the executor reports its actions under; an agent without a workspace has nothing to snapshot. A snapshot
    that cannot start costs the turn nothing: its first action takes the restore point instead.
    """
    if not agent_wrapper.declared_allowed_roots:
        return
    from app.services.checkpoint.snapshot_service import get_snapshot_interceptor

    try:
        get_snapshot_interceptor().begin_turn(
            chat_id=chat_id,
            workspace_path=str(Path(agent_wrapper.declared_allowed_roots[0])),
            turn_id=message_id,
            agent_id=agent_wrapper.agent_id or "default",
        )
    except Exception as e:
        logger.warning("Could not start the turn snapshot for chat %s: %s", chat_id, e)


async def execute_stream_pipeline(
    agent_wrapper: "GeneralAgent",
    query: object,
    chat_history: "list[list[str]] | list[list[str | object]] | list[BaseMessage] | None" = None,
    message_id: str | None = None,
    chat_id: str | None = None,
    cancel_token: "CancellationToken | None" = None,
    steering_token: "SteeringToken | None" = None,
    timezone: str | None = None,
    force_external_agent: str | None = None,
    external_history: bool = False,
    extra_context: dict[str, object] | None = None,
    commit_pending_session: "Callable[[], Awaitable[None]] | None" = None,
) -> AsyncGenerator[dict[str, object], None]:
    """Process query and stream results.

    Args:
        force_external_agent: If set, bypass the LLM and route the query
            directly to the named external agent via RuntimePool. An agent that is
            not available is reported as an error, never answered by another agent.
        external_history: The user agreed to hand the chat's earlier messages to ``force_external_agent``.
        commit_pending_session: Commits the chat's lazy draft, so a new chat's row exists before an interrupt's
            posture is kept; the first interrupt of a new chat can come before the stream loop commits the row.
    """
    message_id = message_id or str(uuid4())
    ch_label, ingress_label = resolve_general_agent_pipeline_labels(agent_wrapper.channel_name)
    logger.info(
        "general_agent_delivery_labels channel_label=%s ingress_label=%s message_id=%s chat_id=%s",
        ch_label,
        ingress_label,
        message_id,
        chat_id or "",
    )

    if chat_id:
        agent_wrapper._runtime_pool_scope_id = chat_id

    if force_external_agent:
        async with aclosing(
            stream_forced_delegate(
                agent_wrapper,
                query,
                force_external_agent,
                cancel_token=cancel_token,
                chat_history=chat_history,
                history_consented=external_history,
            )
        ) as forced_events:
            async for event in forced_events:
                yield event
        return

    query = apply_general_agent_pipeline_banner(query, channel_name=agent_wrapper.channel_name)
    query_preview = query if isinstance(query, str) else "[multimodal]"

    if agent_wrapper.jit_subagents:
        roster_lines = [
            "\n<Available_Team_Roster>",
            "You have access to the following specialized subagents. You can delegate tasks to them using the `delegate_task` tool:",
        ]
        for type_id, cfg_data in agent_wrapper.jit_subagents.items():
            if isinstance(cfg_data, dict):
                label = cfg_data.get("display_name", type_id)
                desc = cfg_data.get("description") or str(cfg_data.get("system_prompt", ""))[:80]
                roster_lines.append(f"  - '{type_id}': [{label}] {desc}")
        roster_lines.append("</Available_Team_Roster>")
        roster_xml = "\n".join(roster_lines)

        if isinstance(query, str):
            query = f"{query}\n{roster_xml}"
        elif isinstance(query, list):
            query = list(query)
            query.append({"type": "text", "text": roster_xml})

    logger.info(f"Agent模式启动: 查询='{query_preview}'")

    from app.config.settings import settings
    from app.platform_utils import get_artifact_processor

    effective_chat_id = chat_id or agent_wrapper.chat_id or "default"
    agent_wrapper._current_chat_id = effective_chat_id

    from app.services.agent.approval_payload import event_awaits_answer
    from app.services.agent.execution_cache import (
        BuiltExecutionUnit,
        ExecutionMode,
        apply_built_unit,
        build_execution_scope_key,
        capture_built_unit,
        compute_execution_fingerprint,
        get_execution_cache,
        hand_back_pooled_unit,
        read_stdio_secrets_digest,
        resolve_execution_mode,
    )
    from app.services.agent.goals.goal_registry import GoalRegistry
    from app.services.agent.parked_overlay import continue_parked_security_overlay, park_security_overlay

    execution_mode = resolve_execution_mode(extra_context)
    scope_key = build_execution_scope_key(effective_chat_id, agent_wrapper.agent_id)
    execution_cache = get_execution_cache()
    use_execution_pool = execution_mode == ExecutionMode.POOLED and scope_key is not None

    async def _core_stream() -> AsyncGenerator[dict[str, object], None]:
        # A resume answers the interrupt its chat parked at, so it runs under the overlay that turn parked with, the
        # stricter of the two. Other runs leave the kept overlay alone: one that fails before the graph takes its input
        # leaves the interrupt pending, and that interrupt's resume still reads the overlay.
        resumes_parked_turn = isinstance(query, Command)
        if resumes_parked_turn:
            agent_wrapper.security_overlay = await continue_parked_security_overlay(
                effective_chat_id, agent_wrapper.security_overlay
            )
        if agent_wrapper.agent is None:
            from .factory import build_general_agent

            raw_user_id = extra_context.get("user_id") if extra_context else None
            user_id = raw_user_id if isinstance(raw_user_id, str) else None
            if use_execution_pool:
                assert scope_key is not None
                fingerprint = compute_execution_fingerprint(
                    agent_wrapper,
                    has_active_goal=await GoalRegistry.has_active_goal(effective_chat_id),
                    stdio_secrets_digest=await read_stdio_secrets_digest(agent_wrapper),
                )

                async def build_unit() -> BuiltExecutionUnit:
                    skill_agent = await build_general_agent(
                        agent_wrapper,
                        effective_chat_id,
                        user_id=user_id,
                    )
                    return capture_built_unit(agent_wrapper, skill_agent)

                from app.services.agent.execution_cache.prewarm.coordinator import (
                    get_turn_prewarm_coordinator,
                )

                # _core_stream runs inside guard_turn(scope_key): this turn is the scope's only active one.
                # A resume continues the turn that parked at an interrupt, so it takes that turn's unit whatever
                # build its own request carries: the call waiting on the answer acts on that unit's browser tab.
                unit = await get_turn_prewarm_coordinator().coalesced_acquire(
                    scope_key,
                    fingerprint,
                    build_unit,
                    holds_turn_guard=True,
                    reuse_parked=resumes_parked_turn,
                )
                apply_built_unit(agent_wrapper, unit)
                if isinstance(extra_context, dict):
                    if extra_context.get("turn_prewarm_still_warming"):
                        yield {
                            "type": "status",
                            "messageId": message_id,
                            "step_key": "turn_prewarm_agent_clear",
                            "status": "success",
                        }
                    brief_status = extra_context.get("memory_brief_status")
                    if isinstance(brief_status, dict) and brief_status.get("reason") == "brief_pending":
                        yield {
                            "type": "status",
                            "messageId": message_id,
                            "step_key": "turn_prewarm_memory_clear",
                            "status": "success",
                        }
            else:
                agent_wrapper.agent = await build_general_agent(
                    agent_wrapper,
                    effective_chat_id,
                    user_id=user_id,
                )

        assert agent_wrapper.agent is not None

        from app.services.agent.stream_session.moa_overlay_setup import (
            MOA_OVERLAY_SKIP_NO_REFERENCE_CONFIGS,
            MOA_OVERLAY_SKIP_NO_REFERENCE_LLMS,
            resolve_moa_overlay_models,
        )

        overlay_cfg, ref_cfgs = await resolve_moa_overlay_models(agent_wrapper.engine_params)
        moa_skip_reason: str | None = None
        if overlay_cfg is not None:
            if not ref_cfgs:
                moa_skip_reason = MOA_OVERLAY_SKIP_NO_REFERENCE_CONFIGS
            elif agent_wrapper.moa_overlay_skip_reason == MOA_OVERLAY_SKIP_NO_REFERENCE_LLMS:
                moa_skip_reason = MOA_OVERLAY_SKIP_NO_REFERENCE_LLMS
        if moa_skip_reason:
            yield {
                "type": "status",
                "messageId": message_id,
                "step_key": "moa_overlay_skipped",
                "status": "warning",
                "data": {"reason": moa_skip_reason},
            }

        from app.ai_agents.extensions.security_policy_extension import (
            refresh_wrapper_security_config,
            sync_wrapper_security_inputs,
        )

        await sync_wrapper_security_inputs(agent_wrapper)
        refresh_wrapper_security_config(agent_wrapper)
        runtime_sec = agent_wrapper.agent.config.security_config
        if runtime_sec is None:
            raise RuntimeError(f"security_config is None after refresh (agent_id={agent_wrapper.agent_id})")
        logger.info(
            "stream_security_snapshot agent=%s yolo=%s auto_mode=%s",
            agent_wrapper.agent_id,
            runtime_sec.yolo_mode_enabled,
            runtime_sec.auto_mode_enabled,
        )
        from myrm_agent_harness.api.hooks import set_security_config

        set_security_config(runtime_sec)
        context = agent_wrapper._build_runtime_context(
            query=query,
            chat_history=chat_history,
            effective_chat_id=effective_chat_id,
        )
        if extra_context:
            context.update(extra_context)

        # Inject goal terminal callback for learnings extraction and queue advancement
        if context.get("goal_provider"):
            from app.ai_agents.general_agent.goal_learnings import (
                build_goal_terminal_callback,
                build_loop_restart_callback,
                retrieve_relevant_learnings,
            )
            from app.services.agent.goals.usage_limit_resume import build_goal_hold_callback

            memory_manager = agent_wrapper.agent.memory_manager
            context["on_goal_terminal"] = build_goal_terminal_callback(
                memory_manager=memory_manager,
                llm=agent_wrapper.agent._extraction_llm or agent_wrapper.agent.llm,
                deep_scan=agent_wrapper.privacy_deep_scan,
            )
            context["on_loop_restart"] = build_loop_restart_callback()
            context["on_goal_hold"] = build_goal_hold_callback()

            # Enrich active goal with relevant historical learnings
            goal_provider = cast("GoalProvider", context["goal_provider"])
            active_goal = await goal_provider.get_active_goal(effective_chat_id)
            if active_goal and memory_manager is not None and not active_goal.metadata.get("relevant_learnings"):
                learnings = await retrieve_relevant_learnings(
                    memory_manager,
                    active_goal.objective,
                )
                if learnings:
                    active_goal.metadata["relevant_learnings"] = learnings

        artifact_processor = get_artifact_processor(
            user_id="sandbox",
            chat_id=effective_chat_id,
            api_prefix=settings.api_prefix,
        )
        agent_wrapper.agent.on_artifacts_ready = artifact_processor.process_artifacts_ready

        from myrm_agent_harness.backends.skills.decorators.version_aware import (
            session_id_var,
        )

        token = session_id_var.set(str(context["session_id"]))

        from app.services.infra.sleep_inhibitor import SleepInhibitor

        # 挂载了桌面会话的运行必须保持屏幕常亮：空闲熄屏会把屏幕锁住，CU 任务因此中断
        keep_display_awake = getattr(agent_wrapper, "_desktop_session", None) is not None
        async with SleepInhibitor.hold(prevent_display_sleep=keep_display_awake):
            from app.services.web_fetch.binding import open_web_fetch_escalation_context

            async with open_web_fetch_escalation_context(
                session_id=str(context["session_id"]),
            ):
                try:
                    _begin_snapshot_turn(agent_wrapper, effective_chat_id, message_id)
                    # process_stream takes the loosely typed shapes its many callers pass; these are the ones run() accepts.
                    async for event in agent_wrapper.agent.run(
                        cast("str | list[dict[str, object]] | Command[object]", query),
                        chat_history=cast("ChatHistoryReq | list[BaseMessage] | None", chat_history),
                        message_id=message_id,
                        context=context,
                        cancel_token=cancel_token,
                        steering_token=steering_token,
                        timezone=timezone,
                    ):
                        if cancel_token and cancel_token.is_cancelled:
                            logger.warning(f"🛑 GeneralAgent 被取消: chat_id={message_id}")
                            break

                        yield event
                finally:
                    try:
                        session_id_var.reset(token)
                    except ValueError:
                        pass

    async def _recorded_stream() -> AsyncGenerator[dict[str, object], None]:
        async for pipeline_event in _core_stream():
            if event_awaits_answer(pipeline_event):
                if commit_pending_session is not None:
                    await commit_pending_session()
                # Stored before the event leaves the server: the answer that resumes this interrupt comes after it.
                await park_security_overlay(effective_chat_id, agent_wrapper.security_overlay)
                agent_wrapper._turn_awaits_answer = True
            yield pipeline_event

    if use_execution_pool:
        assert scope_key is not None
        async with execution_cache.guard_turn(scope_key):
            agent_wrapper._turn_awaits_answer = False
            agent_wrapper._unit_handed_back = False
            try:
                async for pipeline_event in _recorded_stream():
                    yield pipeline_event
            finally:
                # The scope's next turn starts the moment the guard opens, so the unit has to be settled by then,
                # whether this run ended, failed or was cancelled.
                await hand_back_pooled_unit(agent_wrapper, scope_key)
    else:
        async for pipeline_event in _recorded_stream():
            yield pipeline_event
