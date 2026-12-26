"""Context budget snapshots and the GUI breakdown.

[INPUT]
- langchain_core.messages::BaseMessage
- myrm_agent_harness.agent.context_management.infra.runtime_window_clamp::apply_runtime_window_clamp, get_runtime_clamped_window
- myrm_agent_harness.core.config.model_identity::DEFAULT_MAX_CONTEXT_TOKENS, WindowSource
- myrm_agent_harness.core.message_origin::count_user_authored_messages
- myrm_agent_harness.agent.streaming.types::ContextBudgetSnapshot
- myrm_agent_harness.agent.types::AgentRunStatistics
- myrm_agent_harness.toolkits.llms.utils.model_utils::resolve_model_context_window

[OUTPUT]
- compute_context_budget_snapshot: lightweight budget snapshot from provider usage
- resolve_budget_window_for_runtime: resolve (max_context_tokens, window_source) for a run
- resolve_context_budget_breakdown: GUI six-category breakdown from the checkpoint
- resolve_extraction_max_input_chars: bound memory extraction batch input chars to an auxiliary model's window

[POS]
Read-only context accounting shared by the runtime and the GUI. It is separate from the
run lifecycle so the token math (and its tests) do not depend on workspace setup.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage

from myrm_agent_harness.agent.context_management.infra.runtime_window_clamp import (
    apply_runtime_window_clamp,
    get_runtime_clamped_window,
)
from myrm_agent_harness.agent.streaming.types import ContextBudgetSnapshot
from myrm_agent_harness.agent.types import AgentRunStatistics
from myrm_agent_harness.core.config.model_identity import (
    DEFAULT_MAX_CONTEXT_TOKENS,
    WindowSource,
)
from myrm_agent_harness.core.message_origin import count_user_authored_messages
from myrm_agent_harness.toolkits.llms.utils.model_utils import (
    get_model_context_limit,
    resolve_model_context_window,
)

DEFAULT_EXTRACTION_MAX_INPUT_CHARS = 80_000


def resolve_extraction_max_input_chars(
    llm: BaseChatModel | None,
    *,
    default_max_chars: int = DEFAULT_EXTRACTION_MAX_INPUT_CHARS,
) -> int:
    """Bound memory-extraction batch input characters to the extraction model's context window.

    Preserves ``default_max_chars`` for wide-window or unknown-window models while shrinking
    the batch threshold on narrow auxiliary models (e.g., 8K/16K/32K) so ``MemoryExtractor``
    automatically partitions long dialogs into safe episodes without overflowing.
    """
    if llm is None:
        return default_max_chars
    try:
        model_limit = get_model_context_limit(llm)
    except Exception:
        model_limit = None
    if not isinstance(model_limit, int) or model_limit <= 0:
        return default_max_chars
    safe_tokens = max(512, int(model_limit * 0.60) - 2_000) if model_limit >= 8_000 else max(256, int(model_limit * 0.45))
    return min(default_max_chars, safe_tokens * 2)

_VALID_WINDOW_SOURCES: frozenset[str] = frozenset({"declared", "catalog_inferred", "unknown"})


def _parse_window_source(value: object) -> WindowSource | None:
    if value == "declared":
        return "declared"
    if value == "catalog_inferred":
        return "catalog_inferred"
    if value == "unknown":
        return "unknown"
    return None


def resolve_budget_window_for_runtime(
    merged_context: Mapping[str, object] | None,
    llm: BaseChatModel | None,
) -> tuple[int | None, WindowSource]:
    """Resolve the active run's ``(max_context_tokens, window_source)`` for budget snapshots.

    Honors any strictly smaller run-scoped runtime window clamp recorded for ``llm`` so the
    UI context ring matches the active enforcement ceiling after a provider-reported overflow.
    """
    base_tokens: int | None = None
    base_source: WindowSource = "unknown"

    if merged_context:
        goal_dict = merged_context.get("goal")
        if isinstance(goal_dict, Mapping):
            goal_max = goal_dict.get("max_tokens")
            if isinstance(goal_max, int) and not isinstance(goal_max, bool) and goal_max > 0:
                base_tokens, base_source = goal_max, "declared"

        if base_tokens is None:
            raw_source = _parse_window_source(merged_context.get("window_source"))
            raw_ctx = merged_context.get("max_context_tokens")
            if isinstance(raw_ctx, (int, float)) and not isinstance(raw_ctx, bool) and raw_ctx > 0:
                base_tokens, base_source = int(raw_ctx), raw_source or "declared"
            elif raw_source == "unknown":
                base_tokens, base_source = None, "unknown"
            elif llm is not None:
                resolved = resolve_model_context_window(llm)
                base_tokens, base_source = resolved.tokens, resolved.source
    elif llm is not None:
        resolved = resolve_model_context_window(llm)
        base_tokens, base_source = resolved.tokens, resolved.source

    if base_tokens is not None and base_source != "unknown":
        clamped = apply_runtime_window_clamp(base_tokens, merged_context, llm)
        return clamped, ("declared" if clamped < base_tokens else base_source)

    clamped_only = get_runtime_clamped_window(merged_context, llm)
    if clamped_only is not None:
        return clamped_only, "declared"

    return None, "unknown"


def compute_context_budget_snapshot(
    stats: AgentRunStatistics,
    max_context_tokens: int | None,
    *,
    window_source: WindowSource | None = None,
    messages_estimated_tokens: int | None = None,
    bound_tools_overhead_tokens: int | None = None,
    other_tokens: int | None = None,
    turn_count: int | None = None,
    system_prompt_tokens: int | None = None,
    memory_tokens: int | None = None,
    workspace_rules_tokens: int | None = None,
    mcp_tools_tokens: int | None = None,
    skills_tools_tokens: int | None = None,
    builtin_tools_tokens: int | None = None,
) -> ContextBudgetSnapshot | None:
    """Compute a lightweight context budget snapshot from token tracker stats.

    Uses actual prompt_tokens from the LLM provider (provider-reported,
    more accurate than character-based estimation).

    usage_percent is relative to max_context_tokens (user-facing percentage).
    health_status: healthy (<80%), warning (80-90%), critical (>=90%).

    Optional breakdown fields are GUI-only estimates; they do not affect pipeline
    compress/summarize decisions. ``turn_count`` mirrors the runtime
    compress_processor count of messages the user wrote (runtime notices are not
    counted) so the GUI preflight can reuse the same dynamic-threshold input as
    the pipeline.
    """

    if not stats.token_usage or not stats.token_usage.last_call:
        return None

    last_prompt = stats.token_usage.last_call.prompt_tokens
    if last_prompt <= 0:
        return None

    has_known_window = (
        max_context_tokens is not None
        and max_context_tokens > 0
        and window_source != "unknown"
    )
    if not has_known_window:
        effective_source: WindowSource = "unknown"
        max_ctx = DEFAULT_MAX_CONTEXT_TOKENS
        usage_pct = 0.0
        health = "healthy"
    else:
        assert max_context_tokens is not None
        effective_source = window_source if window_source is not None else "declared"
        max_ctx = max_context_tokens
        usage_pct = (last_prompt / max_ctx) * 100
        if usage_pct >= 90:
            health = "critical"
        elif usage_pct >= 80:
            health = "warning"
        else:
            health = "healthy"

    return ContextBudgetSnapshot(
        current_tokens=last_prompt,
        max_context_tokens=max_ctx,
        usage_percent=usage_pct,
        health_status=health,
        window_source=effective_source,
        messages_estimated_tokens=messages_estimated_tokens,
        bound_tools_overhead_tokens=bound_tools_overhead_tokens,
        other_tokens=other_tokens,
        turn_count=turn_count,
        system_prompt_tokens=system_prompt_tokens,
        memory_tokens=memory_tokens,
        workspace_rules_tokens=workspace_rules_tokens,
        mcp_tools_tokens=mcp_tools_tokens,
        skills_tools_tokens=skills_tools_tokens,
        builtin_tools_tokens=builtin_tools_tokens,
    )


async def resolve_context_budget_breakdown(
    *,
    checkpointer: object | None,
    thread_id: str,
    cached_tools: object | None,
    provider_prompt_tokens: int,
    merged_context: dict[str, object] | str | None = None,
) -> dict[str, int]:
    """Resolve GUI breakdown: messages est., tool schema est., system/other remainder,

    along with fine-grained AgentLens 6-category breakdown (System / Memory / Rules / MCP / Skills).
    Also returns ``turn_count`` = number of messages the user wrote in the
    checkpoint (runtime notices excluded), so the preflight can reuse the same
    dynamic-threshold input as compress_processor.
    """

    from myrm_agent_harness.utils.text_utils import get_token_count
    from myrm_agent_harness.utils.token_estimation import (
        estimate_messages_tokens,
        estimate_tool_schema_tokens,
    )

    messages_tokens = 0
    tools_tokens = 0
    turn_count = 0
    has_messages = False

    from myrm_agent_harness.runtime.checkpointing import read_checkpoint_messages

    raw_messages = await read_checkpoint_messages(checkpointer, thread_id)
    messages = [msg for msg in raw_messages if isinstance(msg, BaseMessage)]
    if messages:
        messages_tokens = estimate_messages_tokens(messages)
        turn_count = count_user_authored_messages(messages)
        has_messages = True

    builtin_tokens = 0
    mcp_tokens = 0
    skills_tokens = 0

    if isinstance(cached_tools, Sequence) and cached_tools:
        for t in cached_tools:
            name = getattr(t, "name", "")
            if not name and isinstance(t, dict):
                fn = t.get("function")
                name = fn.get("name", "") if isinstance(fn, dict) else t.get("name", "")
            name_str = str(name)
            # The UI labels these rows as "… tools schema"; count the same wire schema.
            schema_tokens = estimate_tool_schema_tokens(t)
            tools_tokens += schema_tokens
            if name_str.startswith("mcp__") or "mcp" in name_str.lower():
                mcp_tokens += schema_tokens
            elif name_str.startswith("skill_") or "skill" in name_str.lower():
                skills_tokens += schema_tokens
            else:
                builtin_tokens += schema_tokens

    if not has_messages and tools_tokens <= 0:
        return {}

    other_tokens = max(0, provider_prompt_tokens - messages_tokens - tools_tokens)

    # Estimate fine-grained other sub-buckets from merged_context
    system_prompt_tokens = 0
    memory_tokens = 0
    workspace_rules_tokens = 0

    if isinstance(merged_context, dict):
        sp = merged_context.get("system_prompt")
        if isinstance(sp, str) and sp:
            system_prompt_tokens = get_token_count(sp)
        mem = merged_context.get("memory_context") or merged_context.get("retrieved_memory")
        if isinstance(mem, str) and mem:
            memory_tokens = get_token_count(mem)
        rules = merged_context.get("workspace_rules") or merged_context.get("project_rules")
        if isinstance(rules, str) and rules:
            workspace_rules_tokens = get_token_count(rules)
    elif isinstance(merged_context, str) and merged_context:
        import re

        sp_match = re.search(r"<system_prompt>([\s\S]*?)</system_prompt>", merged_context)
        if sp_match:
            system_prompt_tokens = get_token_count(sp_match.group(1))
        mem_match = re.search(r"<memory_context>([\s\S]*?)</memory_context>", merged_context)
        if mem_match:
            memory_tokens = get_token_count(mem_match.group(1))
        rules_match = re.search(r"<workspace_rules>([\s\S]*?)</workspace_rules>", merged_context)
        if rules_match:
            workspace_rules_tokens = get_token_count(rules_match.group(1))

    result: dict[str, int] = {
        "messages_estimated_tokens": messages_tokens,
        "bound_tools_overhead_tokens": tools_tokens,
        "other_tokens": other_tokens,
        "builtin_tools_tokens": builtin_tokens,
        "mcp_tools_tokens": mcp_tokens,
        "skills_tools_tokens": skills_tokens,
    }
    if system_prompt_tokens > 0:
        result["system_prompt_tokens"] = system_prompt_tokens
    if memory_tokens > 0:
        result["memory_tokens"] = memory_tokens
    if workspace_rules_tokens > 0:
        result["workspace_rules_tokens"] = workspace_rules_tokens

    # 仅在 checkpoint 真实可读时返回轮数，避免读取失败时前端误用 0 覆盖本地统计
    if has_messages:
        result["turn_count"] = turn_count
    return result
