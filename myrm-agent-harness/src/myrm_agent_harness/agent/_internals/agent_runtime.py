"""Agent runtime — core execution loop, middleware chain, tool building.

Contains ``run_agent_loop()`` (the full ``BaseAgent._run_internal`` body)
and helper functions that ``BaseAgent`` delegates to.

[INPUT]
- agent.meta_tools.file_ops.observers.snapshot_observer::set_current_message_id (POS: Binds per-turn assistant message id so file snapshots and cumulative diffs are isolated per user round.)
- agent.artifacts::ArtifactContextManager (POS: context manager that owns the lifecycle of every artifact registry, so they are initialised and cleaned up together)
- agent.event_log.logger::EventLogger (POS: Integration façade. Injected into BaseAgent via ``event_log_backend`` param. Async-buffered writes ensure zero impact on the event production hot path.)
- agent.skills.mcp.skill_set::mcp_skills_var (POS: the MCP skills of the run in progress, which the approval stages read)
- agent.streaming.source_tracker::SourceTracker (POS: per-run citation source tracker: stable numbering, resumed numbering across runs, deduplication)
- agent.streaming.stream_executor::STREAM_DONE (POS: stream execution engine; STREAM_DONE is the end-of-stream sentinel object)
- agent.streaming.types::AgentEventType (POS: event type enum for streaming agent responses)
- agent.types::AgentRunStatistics (POS: statistics of one agent run: duration, tool and node counts, token usage, cost, completion status)
- agent.base_agent::BaseAgent (POS: Base Agent — lightweight agent with streaming, token tracking, and artifacts.)
- utils.chat_utils::ChatHistoryReq (POS: chat history types; ChatHistoryReq is the list of [role, content] entries passed in as history)
- utils.runtime.cancellation::CancellationToken (POS: request-level cancellation token for cooperative async cancellation)
- utils.runtime.steering::SteeringToken (POS: steering token: injects a message while the agent runs to interrupt the current tool chain)

[OUTPUT]
- build_middlewares: Build the full middleware chain for a BaseAgent.
- create_registry: Create a fresh ToolRegistry for one build cycle.
- build_tools: Build the resolved tool list via ToolRegistry.
- emit_tools_snapshot: Return a serialisable tools snapshot or ``None`` if empty.
- run_agent_loop: Core agent execution loop.

[POS]
Agent runtime — core execution loop, middleware chain, tool building. Re-exports selected helpers from ``_agent_helpers`` for backward compatibility.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator
from contextlib import nullcontext
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

from langchain_core.runnables.config import RunnableConfig
from langgraph.types import Command

from myrm_agent_harness.agent.artifacts import ArtifactContextManager
from myrm_agent_harness.agent.errors.fault_side import classify_fault_side
from myrm_agent_harness.agent.event_log.logger import EventLogger
from myrm_agent_harness.agent.middlewares._session_context import (
    EFFECTIVE_SECURITY_CONFIG_CONTEXT_KEY,
)
from myrm_agent_harness.agent.middlewares.approval import (
    set_agent_id,
    set_approval_session,
    set_event_logger,
)
from myrm_agent_harness.agent.skills.mcp.skill_set import mcp_skills_var
from myrm_agent_harness.agent.streaming.source_tracker import SourceTracker
from myrm_agent_harness.agent.streaming.stream_executor import (
    STREAM_DONE,
    StreamContext,
    StreamExecutor,
)
from myrm_agent_harness.agent.streaming.types import AgentEventType
from myrm_agent_harness.agent.streaming.utils import (
    set_user_timezone,
    validate_context,
)
from myrm_agent_harness.agent.types import AgentRunStatistics
from myrm_agent_harness.runtime.context.session.session_continuity import HISTORY_MODE_CONTEXT_KEY
from myrm_agent_harness.toolkits.llms.errors.classifier import classify_error
from myrm_agent_harness.utils.logger_utils import get_agent_logger
from myrm_agent_harness.utils.runtime.cancellation import set_cancel_token
from myrm_agent_harness.utils.runtime.progress_sink import (
    create_queue_sink,
    set_tool_progress_sink,
)
from myrm_agent_harness.utils.runtime.steering import set_steering_token
from myrm_agent_harness.utils.token_economics.tracker import init_token_tracker, record_turn_context

from ._agent_build import (
    build_middlewares,
    build_tools,
    create_registry,
    emit_tools_snapshot,
)
from ._agent_helpers import (
    _fire_and_forget,
    bind_run_security,
    effective_round_budget,
    extract_query_text,
    graph_recursion_limit,
    init_usage_ledger,
    pop_checkpoint_incompatible_merged_context,
    reset_all_guards,
    schedule_post_run_idle_tasks,
)
from .agent_recovery import llm_endpoint_info
from .context_budget import compute_context_budget_snapshot, resolve_context_budget_breakdown
from .resume_addressing import address_resume_to_pending
from .run_lifecycle import (
    cleanup_run,
    collect_tracker_stats,
    post_run_events,
)
from .skill_catalog_turn import deliver_bound_skills_catalog, sync_bound_skills_for_resume
from .turn_history import resolve_turn_history, resumed_turn_facts

if TYPE_CHECKING:
    from langchain.agents.middleware.types import AgentState
    from langchain_core.messages import BaseMessage

    from myrm_agent_harness.agent.base_agent import BaseAgent
    from myrm_agent_harness.agent.goals.protocols import GoalProvider
    from myrm_agent_harness.utils.chat_utils import ChatHistoryReq
    from myrm_agent_harness.utils.runtime.cancellation import CancellationToken
    from myrm_agent_harness.utils.runtime.steering import SteeringToken

logger = get_agent_logger(__name__)

# Re-export for backward compatibility
__all__ = [
    "build_middlewares",
    "build_tools",
    "create_registry",
    "emit_tools_snapshot",
    "extract_query_text",
    "init_usage_ledger",
    "pop_checkpoint_incompatible_merged_context",
    "reset_all_guards",
    "run_agent_loop",
    "schedule_post_run_idle_tasks",
]


# ============================================================================
# Core Agent Loop
# ============================================================================


async def run_agent_loop(
    agent_state: BaseAgent,
    query: str | list[dict[str, Any]] | Command[Any],
    chat_history: ChatHistoryReq | list[BaseMessage] | None,
    message_id: str,
    context: dict[str, object] | None,
    cancel_token: CancellationToken | None,
    steering_token: SteeringToken | None,
    timezone: str | None,
) -> AsyncGenerator[dict[str, object]]:
    """Core agent execution loop — the full ``BaseAgent._run_internal`` body."""
    from myrm_agent_harness.agent.streaming.message_builder import (
        build_messages,
        inject_datetime_tags,
        inject_ephemeral_quote,
    )

    message_id = message_id or str(uuid4())
    start_time = time.time()
    is_resume = isinstance(query, Command)
    unattended = bool(
        (context and context.get("unattended_mode"))
        or getattr(agent_state, "unattended_mode", False)
        or getattr(getattr(agent_state, "config", None), "unattended_mode", False)
    )
    round_budget = effective_round_budget(getattr(agent_state, "config", None))
    session_key = str(context.get("approval_session_key") or context.get("session_id") or "") if context else ""
    set_approval_session(session_key)  # the guards reset below are looked up by this session
    reset_all_guards(
        is_resume=is_resume,
        # Guards derive their nudge rounds from the same budget the graph's step limit is made from.
        round_budget=round_budget,
        unattended_mode=unattended,
    )
    # The approval stages read a script's tools from the run's own skills, the set its bash tool runs them from.
    mcp_skills_var.set(agent_state.mcp_skills)

    # Align SnapshotStore / DiffCollector with this assistant turn (server message id).
    # Without this, ContextVar keeps the first auto-generated msg_* across runs and
    # get_initial_file_snapshot() returns an older CREATE row for the same path.
    from myrm_agent_harness.agent.meta_tools.file_ops.observers.snapshot_observer import (
        set_current_message_id,
    )

    set_current_message_id(message_id)

    if agent_state.config.collect_artifacts:
        artifact_ctx_manager: ArtifactContextManager | nullcontext[None] = ArtifactContextManager(message_id=message_id)
    else:
        artifact_ctx_manager = nullcontext()

    async with artifact_ctx_manager:
        _run_tracker = init_token_tracker(budget_checker=agent_state.budget_checker)

        from myrm_agent_harness.agent.context_management.infra.cache_break_detector import (
            init_cache_break_detector,
        )

        init_cache_break_detector()

        if steering_token:
            set_steering_token(steering_token)
        if timezone:
            set_user_timezone(timezone)

        runtime_security = agent_state.config.security_config
        if runtime_security is None:
            from myrm_agent_harness.agent.security.channel_presets import (
                build_channel_security_config,
            )

            channel = agent_state.config.channel_name or "web_chat"
            logger.error(
                "security_config missing on agent.config — applying fail-closed defaults (channel=%s)",
                channel,
            )
            runtime_security = build_channel_security_config(channel, None, local_mode=True)
        bind_run_security(runtime_security)
        from myrm_agent_harness.agent.config.parsers import parse_route_model_id
        from myrm_agent_harness.agent.middlewares._session_context import (
            set_active_message_id,
            set_agent_primary_model_slug,
            set_managed_approval_policy,
        )
        from myrm_agent_harness.agent.security.managed_approval_policy import (
            get_process_managed_approval_policy,
        )

        llm_model = getattr(agent_state.llm, "model_name", None) or getattr(agent_state.llm, "model", None)
        _, primary_model_slug = parse_route_model_id(llm_model or "")
        set_agent_primary_model_slug(primary_model_slug)
        set_managed_approval_policy(get_process_managed_approval_policy())
        set_active_message_id(message_id)
        # UECD spill paths and /files/evicted API use raw chat_id (context["chat_id"]),
        # not approval session_key (often "chat_{id}").
        if context:
            delivery_chat_id = str(context.get("chat_id") or "").strip()
            if delivery_chat_id:
                from myrm_agent_harness.core.context_vars import chat_id_var

                chat_id_var.set(delivery_chat_id)

        # Make sure agent_id is populated from config
        set_agent_id(agent_state.config.agent_id)

        output_queue: asyncio.Queue[dict[str, object] | object] = asyncio.Queue()

        merged_context = await agent_state._setup_workspace(context, message_id)
        merged_context[EFFECTIVE_SECURITY_CONFIG_CONTEXT_KEY] = runtime_security
        # Propagate the assistant-turn message id through the runnable config so
        # LangGraph ToolNode context loss can be self-healed by restore_context_vars.
        merged_context["message_id"] = message_id
        agent_state._last_context = merged_context
        agent_state._init_usage_ledger(merged_context)

        from myrm_agent_harness.agent.middlewares.tooling._mutation_verifier import (
            reset_mutation_state,
        )

        reset_mutation_state()

        # Add locale to merged_context for diagnostic generation
        if agent_state.config.locale:
            merged_context["locale"] = agent_state.config.locale

        # Initialize lifecycle-aware tools (once per agent instance)
        if not agent_state._tools_initialized and agent_state._cached_tools:
            run_config_for_init: dict[str, object] = {
                "configurable": {
                    "context": merged_context,
                },
            }
            try:
                await agent_state._lifecycle_manager.initialize_tools(
                    agent_state._cached_tools,
                    run_config_for_init,  # type: ignore[arg-type]
                )
                agent_state._tools_initialized = True
            except Exception:
                logger.exception(" [Lifecycle] Tool initialization failed, agent startup aborted")
                raise

        event_logger: EventLogger | None = None
        session_id = str(merged_context.get("session_id", message_id))
        if agent_state.event_log_backend is not None:
            event_logger = EventLogger(
                agent_state.event_log_backend,
                session_id,
                agent_id=str(merged_context.get("agent_id", "")) or None,
                task_type=str(merged_context.get("task_type", "")) or None,
            )
            await event_logger.start()

        set_event_logger(event_logger)

        from myrm_agent_harness.core.context_vars import prompt_routing_key_var

        prompt_routing_key_var.set(session_id)

        from myrm_agent_harness.agent.middlewares._session_context import (
            set_active_resolved_tools,
            set_active_tool_registry,
        )

        set_active_tool_registry(agent_state._tool_registry)
        if agent_state._cached_tools is not None:
            set_active_resolved_tools(agent_state._cached_tools)

        # Initialize ToolCallBroadcaster hooks for observability.
        # skill_agent.run() has its own hook init, but the streaming path
        # (agent_runtime → StreamExecutor → astream) bypasses it.
        from myrm_agent_harness.agent.hooks import bootstrap_hook_registry, get_hook_executor, set_hook_executor
        from myrm_agent_harness.agent.streaming.broadcast.tool_call_broadcaster import (
            register_to_hook_registry as register_broadcaster,
        )

        existing_executor = get_hook_executor()
        if existing_executor:
            hook_registry = existing_executor.registry
        else:
            hook_registry = bootstrap_hook_registry()
            register_broadcaster(hook_registry)

        stats = AgentRunStatistics()

        query_text = extract_query_text(query)

        # Store current query as task intent for skill evolution context
        from myrm_agent_harness.agent.skill_agent.context import set_task_intent

        set_task_intent(str(query_text)[:500])

        # Emit USER_TURN hook for auto-capture
        from myrm_agent_harness.agent.hooks.types import HookEvent

        hook_exec = existing_executor or get_hook_executor()
        if hook_exec is not None:
            _fire_and_forget(
                hook_exec.execute(
                    HookEvent.USER_TURN,
                    {
                        "user_input": str(query_text),
                        "session_id": session_key or message_id,
                    },
                )
            )

        from myrm_agent_harness.agent.context_management.infra.evicted import (
            build_delivery_footer,
            emit_evicted_ref,
            persist_evicted_content,
        )
        from myrm_agent_harness.toolkits.web_fetch.processing.spill import (
            set_evicted_content_callbacks,
        )

        set_evicted_content_callbacks(
            persist_fn=persist_evicted_content,
            build_footer_fn=build_delivery_footer,
            emit_ref_fn=emit_evicted_ref,
        )

        logger.step("Agent started")
        query_preview = str(query_text)[:100]
        logger.info("Query: %s%s", query_preview, "..." if len(str(query_text)) > 100 else "")

        tools_snapshot = agent_state._emit_tools_snapshot()
        if tools_snapshot is not None:
            yield {
                "type": AgentEventType.TOOLS_SNAPSHOT.value,
                "data": tools_snapshot,
                "messageId": message_id,
            }

        yield {
            "type": AgentEventType.TASKS_STEPS.value,
            "step_key": "analyzing_query",
            "tool_name": None,
            "messageId": message_id,
        }

        if cancel_token and cancel_token.is_cancelled:
            stats.was_cancelled = True
            agent_state._last_run_stats = stats
            logger.warning(f" 启动前被取消: reason={cancel_token.cancel_reason}")
            yield {
                "type": AgentEventType.CANCELLED.value,
                "data": "Cancelled before start",
                "messageId": message_id,
            }
            cleanup_run(
                stats,
                start_time,
                cancel_token,
                steering_token,
                agent_state.cancel_all_children,
                merged_context=merged_context,
                include_detached=True,
            )
            return

        thread_id = session_key or message_id
        # Consumed here: the declaration concerns this turn's thread only, no middleware needs it.
        requested_history_mode = merged_context.pop(HISTORY_MODE_CONTEXT_KEY, None)

        agent_input: Command[Any] | AgentState[Any]

        if isinstance(query, Command):
            await sync_bound_skills_for_resume(agent_state)
            record_turn_context(resumed_turn_facts())
            resume_command = await address_resume_to_pending(agent_state._agent, query, thread_id)
            agent_input = cast("Command[Any] | AgentState[Any]", resume_command)
            logger.info(f" Resume: {resume_command.resume if hasattr(resume_command, 'resume') else resume_command}")
            # Prompt Cache preservation: Mark as Resume
            merged_context["is_resume"] = True
            merged_context = validate_context(merged_context, agent_state.context_schema)
            merged_context = await agent_state._prepare_context(merged_context)
        else:
            history = await resolve_turn_history(agent_state.checkpointer, thread_id, requested_history_mode)
            fed_history = chat_history if history.feeds_history else None
            messages = build_messages(query, fed_history)
            inject_datetime_tags(messages, fed_history, query)
            catalog_delivery = await deliver_bound_skills_catalog(messages, agent_state, history)
            record_turn_context({**history.telemetry(), **catalog_delivery.telemetry()})

            quote_raw = merged_context.get("quote_attachment")
            if quote_raw is not None and messages:
                from langchain_core.messages import HumanMessage

                from myrm_agent_harness.agent.types import QuoteAttachment

                if isinstance(messages[-1], HumanMessage):
                    if isinstance(quote_raw, QuoteAttachment):
                        messages[-1].additional_kwargs["quote_attachment"] = quote_raw
                    elif (
                        isinstance(quote_raw, dict) and "source_message_id" in quote_raw and "quoted_text" in quote_raw
                    ):
                        messages[-1].additional_kwargs["quote_attachment"] = QuoteAttachment(
                            source_message_id=str(quote_raw["source_message_id"]),
                            quoted_text=str(quote_raw["quoted_text"]),
                        )

            inject_ephemeral_quote(messages)

            from langchain_core.messages import HumanMessage

            from myrm_agent_harness.agent.file_snapshot.restore_inbox import (
                drain_restore_notifications,
            )
            from myrm_agent_harness.agent.sub_agents.notifications import (
                format_active_subagent_context,
            )

            restore_notice = drain_restore_notifications()
            if restore_notice:
                messages.append(
                    HumanMessage(
                        content=restore_notice,
                        additional_kwargs={"is_system_synthetic": True},
                    )
                )
                logger.info(
                    " Injected file-restore notification (%d chars)",
                    len(restore_notice),
                )

            stale_notifications = agent_state._subagent_manager.drain_notifications()
            if stale_notifications:
                messages.append(
                    HumanMessage(
                        content=stale_notifications,
                        additional_kwargs={"is_system_synthetic": True},
                    )
                )
                logger.info(
                    " Injected %d char of stale subagent notification(s)",
                    len(stale_notifications),
                )

            active_ctx = format_active_subagent_context(agent_state._subagent_manager.list_children())
            if active_ctx:
                messages.append(
                    HumanMessage(
                        content=active_ctx,
                        additional_kwargs={"is_system_synthetic": True},
                    )
                )
                logger.info(
                    " Injected active subagent context (%d chars)",
                    len(active_ctx),
                )

            merged_context = validate_context(merged_context, agent_state.context_schema)
            merged_context = await agent_state._prepare_context(merged_context)

            agent_input = cast("AgentState[Any]", {"messages": messages})

        # Strip non-serializable callbacks before LangGraph checkpoint (passed via StreamContext).
        stripped_callbacks = pop_checkpoint_incompatible_merged_context(merged_context)
        goal_provider = cast("GoalProvider | None", stripped_callbacks.get("goal_provider"))
        on_goal_terminal = stripped_callbacks.get("on_goal_terminal")
        on_loop_restart = stripped_callbacks.get("on_loop_restart")
        on_goal_hold = stripped_callbacks.get("on_goal_hold")
        file_content_reader = stripped_callbacks.get("file_content_reader")
        from myrm_agent_harness.agent.middlewares._session_context import (
            set_goal_provider,
        )

        set_goal_provider(goal_provider)

        # --- Goal session invariants (protected paths, tamper snapshot) ---
        if goal_provider and not isinstance(query, Command):
            try:
                from myrm_agent_harness.agent.goals.goal_interceptor import (
                    apply_goal_session_invariants,
                )

                await apply_goal_session_invariants(goal_provider, session_id)
            except Exception as e:
                logger.warning(f"Goal session setup failed: {e}")

        run_config: RunnableConfig = {
            "recursion_limit": graph_recursion_limit(round_budget, agent_state._agent),
            "configurable": {"context": merged_context, "thread_id": thread_id},
        }

        # 动态注入可视化追踪 Callback (如果开启)
        tracing_config = getattr(agent_state.config, "tracing_config", None)
        if tracing_config and getattr(tracing_config, "enable_local_ui", False):
            try:
                from openinference.instrumentation.langchain import (  # type: ignore[import-not-found,unused-ignore]
                    LangChainInstrumentor,
                )

                LangChainInstrumentor().instrument()
                logger.info("Phoenix tracing instrumented successfully.")
            except (ImportError, TypeError):
                logger.warning(
                    "Phoenix is not installed or broken. Please install with `pip install myrm-agent-harness[observability]`"
                )

        assert agent_state._agent is not None

        ctx = StreamContext(
            agent=agent_state._agent,
            agent_input=agent_input,
            merged_context=merged_context,
            run_config=run_config,
            round_budget=round_budget,
            stats=stats,
            message_id=message_id,
            cancel_token=cancel_token,
            steering_token=steering_token,
            source_tracker=SourceTracker(),
            output_queue=output_queue,
            event_logger=event_logger,
            drain_subagent_notifications=agent_state._subagent_manager.drain_notifications,
            llm_info=llm_endpoint_info(agent_state.llm),
            goal_provider=goal_provider,
            on_goal_terminal=on_goal_terminal,
            on_loop_restart=on_loop_restart,
            on_goal_hold=on_goal_hold,
            file_content_reader=file_content_reader,
            llm=agent_state.llm,
            token_tracker=_run_tracker,
            memory_manager=getattr(agent_state, "memory_manager", None),
        )
        executor = StreamExecutor(
            ctx,
            agent_state.fallback_llm,
            agent_state.safety_fallback_llm,
            agent_state._rebuild_agent_with_llm,
            agent_state._failover_used,
            fallback_llms=getattr(agent_state, "fallback_llms", None),
        )

        # A host may resume this generator in a fresh task context per step, which drops the executor bound at
        # the start of the run: bind it again right before the executor task copies the context.
        set_hook_executor(hook_exec)
        set_tool_progress_sink(create_queue_sink(output_queue, message_id))
        set_cancel_token(cancel_token)
        try:
            task = asyncio.create_task(executor.execute())

            while True:
                event = await output_queue.get()
                if event is STREAM_DONE:
                    break
                yield cast("dict[str, object]", event)

            await task
            agent_state._failover_used = executor.failover_used

        except Exception as e:
            from .agent_recovery import diagnose_llm_error

            error_msg, diagnostic_dict = diagnose_llm_error(e, agent_state.llm, agent_state.config.locale)
            error_type = type(e).__name__

            if not stats.error_message:
                stats.record_error(error_type, error_msg)
                logger.error(
                    "Outer loop exception — %s: %s",
                    error_type,
                    error_msg[:300],
                    exc_info=True,
                )
                error_kind = classify_error(e)
                error_event = {
                    "type": AgentEventType.ERROR.value,
                    "error": error_msg,
                    "error_type": error_type,
                    "error_kind": error_kind.value,
                    "messageId": message_id,
                }
                # Deterministic fault-side attribution (pure rules, no LLM).
                error_event["fault_side"] = classify_fault_side(error_kind=error_kind.value).value
                # Add diagnostic_result if available
                if diagnostic_dict:
                    error_event["diagnostic_result"] = diagnostic_dict
                    diagnostic_type = diagnostic_dict.get("error_type")
                    if isinstance(diagnostic_type, str):
                        from myrm_agent_harness.agent.errors.diagnostics import (
                            LLMErrorDiagnostic,
                        )

                        recovery_actions = LLMErrorDiagnostic.get_recovery_actions(
                            diagnostic_type, locale=agent_state.config.locale
                        )
                        if recovery_actions:
                            error_event["recovery_actions"] = recovery_actions
                        # Refine attribution: error_kind may be UNKNOWN while the
                        # diagnostic pinpoints the cause (e.g. api_key/connection).
                        # The unified classifier prefers error_kind and falls back
                        # to error_type.
                        error_event["fault_side"] = classify_fault_side(
                            error_kind=error_kind.value,
                            error_type=diagnostic_type,
                        ).value
                # Persist the error to the event journal so trace reconstruction
                # sees fatal errors raised outside the executor (e.g. during task
                # teardown). Mirrors the executor's persistence path. Best-effort:
                # logging must never mask the outer-loop error being reported.
                if event_logger is not None:
                    try:
                        persisted = dict(error_event)
                        persisted.pop("type", None)
                        persisted.pop("messageId", None)
                        await event_logger.log(AgentEventType.ERROR.value, persisted)
                    except Exception as log_err:
                        logger.error("Failed to persist outer-loop error event: %s", log_err)
                yield error_event

        finally:
            if event_logger is not None:
                try:
                    await event_logger.close()
                except Exception:
                    logger.debug("EventLogger close error", exc_info=True)

        # Collect token stats BEFORE post_run_events so message_end includes usage.
        collect_tracker_stats(stats, tracker=_run_tracker)

        goal_dict = merged_context.get("goal")
        if isinstance(goal_dict, dict) and "max_tokens" in goal_dict and goal_dict["max_tokens"]:
            max_ctx = goal_dict["max_tokens"]
        else:
            max_ctx = merged_context.get("max_context_tokens") if merged_context else None

        provider_prompt_tokens = (
            stats.token_usage.last_call.prompt_tokens if stats.token_usage and stats.token_usage.last_call else 0
        )
        stats.context_budget = compute_context_budget_snapshot(
            stats,
            int(max_ctx) if max_ctx is not None else None,
            **(
                await resolve_context_budget_breakdown(
                    checkpointer=agent_state.checkpointer,
                    thread_id=thread_id,
                    cached_tools=agent_state._cached_tools,
                    provider_prompt_tokens=provider_prompt_tokens,
                    merged_context=merged_context,
                )
            ),
        )
        agent_state._last_run_stats = stats

        # Artifacts must be collected before cleanup_run clears the executor.
        async for event in post_run_events(
            stats,
            message_id,
            merged_context,
            agent_state.config.collect_artifacts,
            agent_state.on_artifacts_ready,
            tracker=_run_tracker,
        ):
            yield event

        cleanup_run(
            stats,
            start_time,
            cancel_token,
            steering_token,
            agent_state.cancel_all_children,
            merged_context=merged_context,
            include_detached=stats.was_cancelled,
        )

        if not stats.was_cancelled:
            logger.info(
                "Agent execution completed; final answer streaming %s",
                "completed" if executor.streaming_final_answer else "not detected",
            )
        usage_info = f", tokens: {stats.token_usage.total_tokens}" if stats.token_usage else ""
        cost_info = f", cost: ${stats.cost_usd:.6f}" if stats.cost_usd > 0 else ""
        logger.info(
            "Execution stats [duration: %.2fs, nodes: %d, tool_calls: %d, msg_chunks: %d%s%s]",
            stats.total_duration_seconds,
            stats.node_execution_count,
            stats.tool_call_count,
            stats.message_chunk_count,
            usage_info,
            cost_info,
        )

        schedule_post_run_idle_tasks(merged_context)
