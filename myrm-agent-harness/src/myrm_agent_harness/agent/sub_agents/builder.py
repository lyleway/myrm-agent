"""Subagent construction helpers — tool filtering, model resolution, token merge.

Pure functions and utilities used by SubagentManager to prepare child agents.

[INPUT]
- agent.base_agent::BaseAgent (POS: Base Agent — lightweight agent with streaming, token tracking, and artifacts.)
- utils.token_economics.tracker::TokenTracker (POS: LLM call metadata tracker. ContextVar-based request-level tracking supporting both streaming and non-streaming modes.)
- agent.types::AgentRuntimeConfig (POS: Agent core runtime type definitions. Defines completion status, run statistics, quote attachments, workspace bindings, and runtime specs.)
- agent.sub_agents.types::DelegationCapabilityManifest (POS: Subagent subsystem core type definitions. Defines all subagent-related data types, enums, and protocols.)
- core.security.tool_registry::resolve_permission_type (POS: tool name → permission type)
- toolkits.mcp.config::is_mcp_tool_name (POS: ``mcp__{server}__{tool}`` name recognition)

[OUTPUT]
- build_parent_delegatable_toolkit: Parent tools eligible for L3 child ⊆ parent delegation.
- filter_tools: Apply tool safety isolation after catalog admission; READ_ONLY_SANDBOX configs also drop every MCP tool, external-agent sessions and knowledge-store writes.
- resolve_llm: Resolve child LLM with optional complexity-tier routing.
- truncate_result: Truncate text to approximate token limit (4 chars per token).
- merge_child_stats: Merge child agent's token usage into the parent tracker.
- build_child_agent: Build a child agent with filtered tools, inherited budget state, and a stable system prompt.

[POS]
Subagent construction helpers. Prepare child agents without business-layer dependencies.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from langchain_core.tools import BaseTool

from myrm_agent_harness.core.security.tool_registry import resolve_permission_type
from myrm_agent_harness.toolkits.mcp.config import is_mcp_tool_name
from myrm_agent_harness.utils.logger_utils import get_agent_logger

from .budget import DelegationBudgetState
from .checkpointer import get_subagent_checkpointer
from .delegation_policy import get_effective_leaf_blocked_tools
from .types import DELEGATION_CAPABILITY_MANIFEST, SubagentConfig, WorkspacePolicy

if TYPE_CHECKING:
    from myrm_agent_harness.agent.base_agent import BaseAgent

logger = get_agent_logger(__name__)


_HANDOVER_PROTOCOL_PROMPT = (
    "[Handover Protocol]\n"
    "When you have completed your task, you MUST output a structured handover state before finishing.\n"
    "Format your handover state exactly like this XML block:\n"
    "<handover>\n"
    "{\n"
    '  "summary": "Concise high-level summary of findings or actions taken",\n'
    '  "findings": [{"finding": "core discovery", "evidence": "supporting data or file:line", "confidence": "high|medium|low"}],\n'
    '  "citations": ["list of source URLs or docs referenced"],\n'
    '  "artifact_refs": ["vault://... or file paths generated"],\n'
    '  "context_artifacts": ["prerequisite files/artifacts required by downstream agents"],\n'
    '  "task_completed": ["list of completed items"],\n'
    '  "pending_todos": ["list of items left for the next agent"],\n'
    '  "risks_or_notes": ["any risks, warnings, or pitfalls"],\n'
    '  "relevant_files": ["files that are relevant to this task"]\n'
    "}\n"
    "</handover>"
)


def build_parent_delegatable_toolkit(parent_agent: BaseAgent) -> list[BaseTool]:
    """Return tools the parent may delegate to children (L3 child ⊆ parent).

    Prefer ``_cached_tools`` (Turn1-bound runtime set), then registry resolve(),
    then ``user_tools`` so session-bound capabilities (e.g. browser_*_tool) remain
    delegatable even when not yet in the Turn1 resolve snapshot.
    """
    by_name: dict[str, BaseTool] = {}

    cached = getattr(parent_agent, "_cached_tools", None)
    if cached:
        for tool in cached:
            by_name[tool.name] = tool

    registry = getattr(parent_agent, "_tool_registry", None)
    if registry is not None:
        for tool in registry.resolve():
            by_name.setdefault(tool.name, tool)

    for tool in getattr(parent_agent, "user_tools", []) or []:
        name = getattr(tool, "name", None)
        if isinstance(name, str):
            by_name.setdefault(name, tool)

    return list(by_name.values())


# Permission types the ``readonly`` security profile denies besides file writes: a read-only child
# neither starts an external agent session nor writes the shared knowledge store.
_READ_ONLY_FORBIDDEN_PERMISSIONS = frozenset({"invoke_external_agent", "knowledge_write"})


def _escapes_read_only_sandbox(tool_name: str) -> bool:
    """True for a tool whose effect reaches beyond the read-only child's workspace.

    Every MCP tool counts: a server's own statement that a tool only reads is not something the host can check.
    """
    return is_mcp_tool_name(tool_name) or resolve_permission_type(tool_name) in _READ_ONLY_FORBIDDEN_PERMISSIONS


def filter_tools(config: SubagentConfig, parent_tools: list[BaseTool]) -> list[BaseTool]:
    """Apply tool safety isolation (L1-L3; L0 is enforced by delegate_task).

    L1: DelegationCapabilityManifest.leaf_blocked_tools (always blocked)
    L2: config.tools (allowlist; None inherits every parent tool, () grants none) + config.disallowed_tools
        (blocklist); a READ_ONLY_SANDBOX config also drops every tool that escapes the sandbox (MCP tools,
        external agent sessions, knowledge-store writes)
    L3: child ⊆ parent intersection
    """
    parent_tool_names = {t.name for t in parent_tools}
    leaf_blocked_tools = get_effective_leaf_blocked_tools(DELEGATION_CAPABILITY_MANIFEST.leaf_blocked_tools)
    blocked = leaf_blocked_tools | config.disallowed_tools
    read_only_sandbox = config.workspace_policy == WorkspacePolicy.READ_ONLY_SANDBOX

    blocked_by_l1: list[str] = []
    blocked_by_l2: list[str] = []
    filtered: list[BaseTool] = []
    for tool in parent_tools:
        if tool.name in blocked:
            if tool.name in leaf_blocked_tools:
                blocked_by_l1.append(tool.name)
            else:
                blocked_by_l2.append(tool.name)
            continue
        if (config.tools is not None and tool.name not in config.tools) or (
            read_only_sandbox and _escapes_read_only_sandbox(tool.name)
        ):
            blocked_by_l2.append(tool.name)
            continue
        filtered.append(tool)

    if blocked_by_l1 or blocked_by_l2:
        logger.debug(
            "[subagent] Tool filter: L1(global)=%s, L2(config)=%s, passed=%d/%d",
            sorted(blocked_by_l1),
            sorted(blocked_by_l2),
            len(filtered),
            len(parent_tools),
        )

    if config.tools:
        missing = set(config.tools) - parent_tool_names - blocked
        if missing:
            logger.warning("[subagent] Tools not available in parent: %s", sorted(missing))

    return filtered


async def resolve_llm(
    config: SubagentConfig,
    parent_agent: BaseAgent,
    complexity_tier: str | None = None,
    task_description: str | None = None,
) -> object:
    """Resolve LLM via 4-level chain: config.llm → model_resolver → config.model log → parent LLM.

    Level 1: config.llm — pre-built LLM instance (set by business layer)
    Level 2: model_resolver — resolves model name (or "default" for auto-routing) to LLM
    Level 3: config.model without resolver — logged, falls through to parent
    Level 4: parent LLM — inherited from parent agent (default)
    """
    if config.llm is not None:
        logger.info("[subagent] Using config.llm override (type=%s)", type(config.llm).__name__)
        return config.llm
    if config.model or config.model_resolver is not None:
        effective_model = config.model or "default"
        if config.model_resolver is not None:
            try:
                resolved = await config.model_resolver.resolve(
                    effective_model,
                    complexity_tier=complexity_tier,
                    task_description=task_description,
                )
                logger.info("[subagent] Resolved model '%s' via model_resolver", effective_model)
                return resolved
            except Exception as e:
                logger.warning(
                    "[subagent] model_resolver failed for '%s', falling back to parent LLM: %s",
                    effective_model,
                    e,
                )
        else:
            logger.info(
                "[subagent] Model '%s' requested but no model_resolver provided; "
                "falling back to parent LLM. Set config.llm or config.model_resolver.",
                config.model,
            )
    return parent_agent.llm


def truncate_result(text: str, max_tokens: int | None) -> str:
    """Truncate text to approximate token limit (4 chars ≈ 1 token)."""
    if not max_tokens or not text:
        return text
    char_limit = max_tokens * 4
    if len(text) <= char_limit:
        return text
    return text[:char_limit] + f"\n\n[Truncated: output exceeded {max_tokens} token limit]"


def merge_child_stats(parent_tracker: object, child_stats: object) -> None:
    """Merge child agent's token usage into the parent tracker.

    child_agent.run() manages its own TokenTracker via ContextVar internally,
    so we retrieve the actual usage from child_stats (AgentRunStatistics)
    instead of relying on a shared ContextVar scope.
    """
    from myrm_agent_harness.utils.token_economics.tracker import _TOKEN_USAGE_FIELDS, TokenTracker, TokenUsage

    if not isinstance(parent_tracker, TokenTracker):
        return

    child_usage = getattr(child_stats, "token_usage", None)
    if not isinstance(child_usage, TokenUsage):
        return

    for field_name in _TOKEN_USAGE_FIELDS:
        current = getattr(parent_tracker.usage, field_name)
        child_val = getattr(child_usage, field_name)
        setattr(parent_tracker.usage, field_name, current + child_val)

    child_model_usage: dict[str, object] | None = getattr(child_stats, "model_usage", None)
    if child_model_usage:
        for model, model_data in child_model_usage.items():
            if model not in parent_tracker.model_usage:
                parent_tracker.model_usage[model] = TokenUsage()
            target = parent_tracker.model_usage[model]
            if isinstance(model_data, dict):
                for f in _TOKEN_USAGE_FIELDS:
                    setattr(target, f, getattr(target, f) + model_data.get(f, 0))
                cost_usd = model_data.get("cost_usd", 0.0)
                if isinstance(cost_usd, (int, float)):
                    parent_tracker.model_cost[model] = parent_tracker.model_cost.get(model, 0.0) + cost_usd

    cost_usd = getattr(child_stats, "cost_usd", 0.0)
    if isinstance(cost_usd, (int, float)):
        parent_tracker.total_cost_usd += cost_usd

    child_cost_status = getattr(child_stats, "cost_status", "unknown")
    if child_cost_status == "actual" or (parent_tracker.cost_status == "unknown" and child_cost_status != "unknown"):
        parent_tracker.cost_status = child_cost_status


async def build_child_agent(
    config: SubagentConfig,
    tools: list[BaseTool],
    task_description: str,
    parent_agent: BaseAgent,
    current_depth: int,
    complexity_tier: str | None = None,
) -> BaseAgent:
    """Build a child agent with filtered tools and resolved LLM.

    When config.agent_factory is set, delegates full construction to the
    business-layer factory (e.g., creating a SkillAgent with memory, skills,
    MCP). Otherwise, creates a bare BaseAgent.

    checkpointer: bare BaseAgent children get the process-wide shared subagent
    checkpointer (thread_id == task_id), so HITL approval (GraphInterrupt) works
    and resume passes can restore the interrupted thread. The shared saver is a
    distinct instance from the parent's checkpointer, so child message history
    never pollutes the parent thread. AgentFactory implementations may provide
    their own.
    """
    if config.agent_factory is not None:
        logger.info("[subagent] Using AgentFactory for child agent construction")
        child = cast(
            "BaseAgent",
            await config.agent_factory.build(
                config=config,
                tools=cast("list[object]", tools),
                task_description=task_description,
                parent_agent=parent_agent,
                current_depth=current_depth,
                complexity_tier=complexity_tier,
            ),
        )
        _inherit_child_runtime_limits(child, parent_agent, current_depth, config)
        return child

    from langchain_core.language_models import BaseChatModel

    from myrm_agent_harness.agent.base_agent import BaseAgent
    from myrm_agent_harness.agent.middlewares import create_context_pipeline_middleware

    # A forked history already opens with the parent's SystemMessage; a configured prompt would be
    # prepended as a second one.
    if config.context_mode == "fork":
        system_prompt = ""
    else:
        system_prompt = config.system_prompt
        system_prompt = (
            f"{system_prompt}\n\n{_HANDOVER_PROTOCOL_PROMPT}" if system_prompt else _HANDOVER_PROTOCOL_PROMPT
        )

    llm = cast(
        BaseChatModel,
        await resolve_llm(config, parent_agent, complexity_tier=complexity_tier, task_description=task_description),
    )

    from myrm_agent_harness.agent.types import AgentRuntimeConfig

    middlewares = []
    parent_engine_params = parent_agent.config.engine_params
    if parent_engine_params.enable_context_compression:
        middlewares.append(
            create_context_pipeline_middleware(
                llm=llm,
                enable_active_tool_prune=parent_engine_params.enable_active_tool_prune,
                active_prune_threshold_tokens=parent_engine_params.active_prune_threshold_tokens,
            )
        )

    child = BaseAgent(
        llm=llm,
        executor=parent_agent.executor,
        system_prompt=system_prompt,
        tools=tools,
        middlewares=middlewares,
        checkpointer=get_subagent_checkpointer(),
        config=AgentRuntimeConfig(
            # Recursion budget is owned by the subagent's max_turns — independent of the
            # parent's recursion_limit, so a configured max_turns is never silently
            # truncated by a lower parent limit.
            recursion_limit=config.max_turns * 2,
            timeout_seconds=(
                parent_agent.config.engine_params.timeout_seconds
                if parent_agent.config.engine_params.timeout_seconds is not None
                else config.timeout_seconds
            ),
            collect_artifacts=False,
            security_config=parent_agent.config.security_config,
            engine_params=parent_agent.config.engine_params,
        ),
    )
    _inherit_child_runtime_limits(child, parent_agent, current_depth, config)
    return child


def _inherit_child_runtime_limits(
    child: BaseAgent,
    parent_agent: BaseAgent,
    current_depth: int,
    config: SubagentConfig,
) -> None:
    """Attach parent-scoped delegation limits to the child manager."""
    parent_manager = getattr(parent_agent, "_subagent_manager", None)
    budget_state = getattr(parent_manager, "budget_state", None)
    if not isinstance(budget_state, DelegationBudgetState):
        budget_state = DelegationBudgetState(max_descendants=config.max_descendants_per_run)

    parent_limit = getattr(parent_manager, "_max_children_per_agent", config.max_children_per_agent)
    max_children = min(
        max(1, int(parent_limit)),
        max(1, config.max_children_per_agent),
    )
    child._subagent_manager.inherit_runtime_limits(
        current_depth=current_depth + 1,
        budget_state=budget_state,
        max_children_per_agent=max_children,
    )
