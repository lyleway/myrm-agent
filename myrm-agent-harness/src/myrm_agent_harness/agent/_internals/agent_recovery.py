"""Agent recovery strategies — context overflow and LLM failover.

Shared recovery functions used by ``base_agent.py`` and ``streaming/recovery/stream_recovery.py``.

[INPUT]
- agent.base_agent::BaseAgent (POS: Base Agent — lightweight agent with streaming, token tracking, and artifacts.)
- agent.context_management.infra.schemas::ContextConfig (POS: Planner Schema Definitions)
- agent.errors.diagnostics::ErrorContext (POS: error diagnosis context: model name, custom-endpoint flag and base URL)
- core.message_origin::is_user_authored_human_message, runtime_human_message (POS: Message-provenance primitives shared by the approval, security, memory-context and context-management layers.)

[OUTPUT]
- emergency_compact: Aggressively compact *messages* in-place after a context overflow.
- truncate_oldest_rounds: Drop the oldest API-round groups from *messages* in-place.
- rebuild_agent_graph: Compile the agent's graph again from its cached tools, middlewares and system prompt.
- rebuild_agent_with_llm: Rebuild agent graph with a different LLM for failover.
- diagnose_llm_error: Diagnose an LLM error and return (enhanced_message, diagnostic_dict).
- llm_endpoint_info: The model name and endpoint of an LLM, as the stream recovery and its diagnostics read them.

[POS]
Agent recovery strategies — context overflow, LLM failover and recompiling an agent's graph from its cached tools.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from langchain_core.messages import BaseMessage, SystemMessage

from myrm_agent_harness.core.message_origin import is_user_authored_human_message, runtime_human_message
from myrm_agent_harness.utils.logger_utils import get_agent_logger

if TYPE_CHECKING:
    from langchain.agents.middleware import AgentMiddleware
    from langchain_core.language_models import BaseChatModel
    from langgraph.graph.state import CompiledStateGraph

    from myrm_agent_harness.agent.base_agent import BaseAgent

logger = get_agent_logger(__name__)


# ============================================================================
# Context Overflow Recovery
# ============================================================================


async def emergency_compact(messages: list[BaseMessage]) -> int:
    """Aggressively compact *messages* in-place after a context overflow.

    Phase 1: Deterministic active tool-result prune with zero LLM cost and
             force_prune enabled.
    Phase 2: Priority-aware message compression with zeroed thresholds.
    Returns the total number of tokens saved.
    """
    from myrm_agent_harness.agent.context_management.infra.schemas import ContextConfig
    from myrm_agent_harness.agent.context_management.pipeline.base import ProcessorContext
    from myrm_agent_harness.agent.context_management.pipeline.processors.active_tool_result_prune_processor import (
        ActiveToolResultPruneProcessor,
    )
    from myrm_agent_harness.agent.context_management.strategies.compactor.compactor import (
        compress_messages_async,
    )

    total_saved = 0

    # Phase 1: Deterministic active tool prune (zero LLM cost)
    pruner = ActiveToolResultPruneProcessor(
        threshold_tokens=1024,
        keep_recent_calls=1,
        min_reclaim_tokens=0,
        enable_memory_fallback=True,
    )
    ctx = ProcessorContext(
        messages=messages,
        user_query="emergency_recovery",
        metadata={"force_prune": True, "prune_reason": "emergency_recovery"},
    )
    if await pruner.should_process(ctx):
        ctx = await pruner.process(ctx)
        messages[:] = ctx.messages
        total_saved += ctx.tokens_saved

    # Phase 2: Priority-aware compactor fallback
    emergency_cfg = ContextConfig(
        max_context_tokens=1,
        compress_min_save=0,
        keep_recent_calls=2,
    )
    compressed_msgs, compactor_saved = await compress_messages_async(
        messages,
        dynamic_min_save=0,
        config=emergency_cfg,
    )
    if compactor_saved > 0 and compressed_msgs is not messages:
        messages[:] = compressed_msgs
    total_saved += compactor_saved

    logger.warning(
        f" Emergency compaction: saved {total_saved} tokens (active_prune={ctx.tokens_saved}, compactor={compactor_saved}) from {len(messages)} messages"
    )
    return total_saved


_TRUNCATION_MARKER = "[earlier conversation truncated for context recovery]"
_TRUNCATE_RATIO = 0.2


def truncate_oldest_rounds(messages: list[BaseMessage]) -> int:
    """Drop the oldest API-round groups from *messages* in-place.

    Keeps SystemMessages at the front intact. Groups non-system messages
    into API rounds (the user's message → AI → Tool*, with the runtime's
    notices staying inside their round) and drops the oldest ~20 %
    (minimum 1 group). Inserts a runtime notice marker at the
    truncation point so the LLM knows context was lost.

    Returns estimated tokens freed.
    """
    from myrm_agent_harness.utils.token_estimation import estimate_messages_tokens

    system_prefix: list[BaseMessage] = []
    rest_start = 0
    for i, msg in enumerate(messages):
        if isinstance(msg, SystemMessage):
            system_prefix.append(msg)
            rest_start = i + 1
        else:
            break

    rest = messages[rest_start:]
    if not rest:
        return 0

    groups: list[list[BaseMessage]] = []
    current: list[BaseMessage] = []
    for msg in rest:
        # A round opens with the user's own message; a notice the runtime appended inside a tool loop must not
        # split the loop, or the oldest group could be the user's request of the turn in progress.
        if is_user_authored_human_message(msg) and current:
            groups.append(current)
            current = [msg]
        else:
            current.append(msg)
    if current:
        groups.append(current)

    if len(groups) < 2:
        return 0

    drop_count = max(1, int(len(groups) * _TRUNCATE_RATIO))
    drop_count = min(drop_count, len(groups) - 1)

    dropped_msgs: list[BaseMessage] = []
    for g in groups[:drop_count]:
        dropped_msgs.extend(g)
    freed = estimate_messages_tokens(dropped_msgs)

    kept = groups[drop_count:]
    marker = runtime_human_message(_TRUNCATION_MARKER)

    messages.clear()
    messages.extend(system_prefix)
    messages.append(marker)
    for g in kept:
        messages.extend(g)

    logger.warning(
        f" Head truncation: dropped {drop_count}/{len(groups)} round groups, "
        f"freed ~{freed} tokens, {len(messages)} messages remaining"
    )
    return freed


# ============================================================================
# LLM Failover
# ============================================================================


def rebuild_agent_graph(agent: BaseAgent) -> CompiledStateGraph[Any, Any, Any, Any]:
    """Compile the agent's graph again from its cached tools, middlewares and system prompt.

    The model is bound to the tools the graph was compiled with, so a change of ``_cached_tools`` reaches it only
    through this. Returns the new graph so the caller can re-bind a stream that already holds the old one.
    """
    from langchain.agents import create_agent

    graph = create_agent(
        model=agent.llm,
        tools=agent._cached_tools,
        system_prompt=agent._cached_system_prompt,
        middleware=cast("list[AgentMiddleware[Any, Any]]", agent._cached_middlewares),
        context_schema=agent.context_schema,
        checkpointer=agent.checkpointer,
    )
    agent._agent = graph
    return graph


def rebuild_agent_with_llm(agent: BaseAgent, new_llm: BaseChatModel) -> CompiledStateGraph[Any, Any, Any, Any]:
    """Rebuild agent graph with a different LLM for failover.

    Reuses the cached tools / middlewares / system prompt so the only
    change is the LLM itself. Returns the newly compiled graph so the
    caller can re-bind the active stream (StreamContext.agent) to it.
    """
    from myrm_agent_harness.agent.context_management.preheat import (
        CacheKeepAliveManager,
        needs_explicit_preheat,
    )

    agent.llm = new_llm
    graph = rebuild_agent_graph(agent)

    if agent._cache_keepalive is not None:
        agent._cache_keepalive.stop()
        agent._cache_keepalive = None

    new_model_name = getattr(new_llm, "model_name", "") or getattr(new_llm, "model", "") or ""
    if agent._cached_system_prompt and needs_explicit_preheat(new_model_name):
        agent._cache_keepalive = CacheKeepAliveManager(new_llm, agent._cached_system_prompt, new_model_name)
        agent._cache_keepalive.start()

    return graph


# ============================================================================
# Error Diagnostics
# ============================================================================


def llm_endpoint_info(llm: BaseChatModel | None) -> dict[str, str | None] | None:
    """The model name and endpoint of *llm* for error diagnostics; ``None`` when it names no model."""
    if not llm:
        return None
    # `model_name` on a LangChain chat model may exist but be None; still prefer `model` when so.
    model_name = getattr(llm, "model_name", None) or getattr(llm, "model", None)
    if not model_name:
        return None
    # `base_url` is a compatibility alias; the canonical field is `api_base`.
    api_base = getattr(llm, "api_base", None) or getattr(llm, "base_url", None)
    return {
        "model_name": str(model_name),
        "api_base": str(api_base) if api_base else None,
        "base_url": str(api_base) if api_base else None,
    }


def diagnose_llm_error(
    exc: Exception,
    llm: BaseChatModel,
    locale: str | None,
) -> tuple[str, dict[str, object] | None]:
    """Diagnose an LLM error and return (enhanced_message, diagnostic_dict).

    Returns the original error string and ``None`` if diagnostics fail.
    """
    from myrm_agent_harness.agent.errors.diagnostics import (
        ErrorContext,
        LLMErrorDiagnostic,
    )

    error_msg = str(exc)
    diagnostic_dict: dict[str, object] | None = None
    try:
        model_name = getattr(llm, "model_name", getattr(llm, "model", "unknown"))
        # `base_url` is a compatibility alias; the canonical field is `api_base`.
        base_url = getattr(llm, "api_base", None) or getattr(llm, "base_url", None)
        ctx = ErrorContext(
            model_name=str(model_name),
            is_custom_endpoint=base_url is not None,
            base_url=str(base_url) if base_url else None,
        )
        diagnostic = LLMErrorDiagnostic.diagnose(exc, ctx, locale=locale)
        diagnostic_dict = {
            "error_type": diagnostic.error_type,
            "user_message": diagnostic.user_message,
            "resolution_steps": diagnostic.resolution_steps,
            "locale": diagnostic.locale,
        }
        resolution_steps = "\n".join(f" - {step}" for step in diagnostic.resolution_steps)
        error_msg = f"{diagnostic.user_message}\n\nResolution steps:\n{resolution_steps}"
        logger.error(f" {diagnostic.user_message}")
        logger.error(f"Resolution steps:\n{resolution_steps}")
    except Exception:
        logger.error(
            "Diagnostic failed for %s: %s",
            type(exc).__name__,
            str(exc)[:300],
            exc_info=True,
        )

    return error_msg, diagnostic_dict
