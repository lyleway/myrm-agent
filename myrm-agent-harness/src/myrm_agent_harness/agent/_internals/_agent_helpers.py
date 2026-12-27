"""Agent runtime helper functions.

Per-run guard resets, child-run guard isolation, query text extraction, idle task scheduling,
usage ledger initialization.

[INPUT]
- agent.middlewares (POS: guard/state reset functions)
- agent.security (POS: security guard reset functions, loop guard default round budget)
- core.context_vars (POS: scoped_value, approval_session_var, access_grants_var, approved_script_calls_var, open_access_grants)
- agent.skills.mcp.skill_set::McpSkillSet, mcp_skills_var (POS: the MCP skills of the run in progress, which a nested run hands back)
- core.security.tool_registry::McpToolSafety, mcp_tool_safety_var (POS: the MCP tool safety records of the run in progress, which a nested run hands back)
- agent.background_worker (POS: idle task scheduling)
- agent.streaming.stream_executor::StreamCallbacks (POS: the host callbacks of a run, each typed as the StreamContext field it feeds)
- utils.token_economics (POS: UsageLedger)

[OUTPUT]
- bind_run_mcp: Bind the MCP skills and MCP tool safety records of a run's agent.
- bind_run_security: Bind a run's security config and open its directory grants.
- effective_round_budget: How many model rounds a run may take, from its configured recursion_limit.
- graph_recursion_limit: The step limit that lets a compiled graph run a given number of model rounds.
- reset_all_guards: Reset all per-request guard state before a new agent run.
- isolated_run_guards: Run a nested agent on per-run guards of its own, handing the caller's back untouched afterwards.
- child_run_scope: Run a child agent inline as a sub-agent under its own session, on isolated guards.
- ephemeral_run_scope: Isolated guards for a nested run that keeps its caller's identity and is never resumed.
- release_child_run_state: Drop what a finished child's session kept (its loop guard).
- extract_query_text: Extract human-readable query string from various input types.
- schedule_post_run_idle_tasks: Enqueue background idle tasks after a successful agent run.
- init_usage_ledger: Attach a UsageLedger to the current request scope.
- pop_checkpoint_incompatible_merged_context: Strip non-serializable callbacks from merged_context before LangGraph checkpoint; returns them as StreamCallbacks.

[POS]
Agent runtime helper functions — round budget and graph step limit, guard resets, child-run guard isolation, query extraction, idle tasks, usage ledger, checkpoint-safe context stripping.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine, Iterator
from contextlib import ExitStack, contextmanager
from typing import TYPE_CHECKING, cast

from myrm_agent_harness.agent.security.guards.loop_guard import DEFAULT_ROUND_BUDGET
from myrm_agent_harness.agent.skills.mcp.skill_set import McpSkillSet, mcp_skills_var
from myrm_agent_harness.core.context_vars import (
    access_grants_var,
    approval_session_var,
    approved_script_calls_var,
    open_access_grants,
    scoped_value,
)
from myrm_agent_harness.core.security.tool_registry import McpToolSafety, mcp_tool_safety_var
from myrm_agent_harness.utils.logger_utils import get_agent_logger
from myrm_agent_harness.utils.token_economics.tracker import set_usage_ledger

if TYPE_CHECKING:
    from myrm_agent_harness.agent.streaming.stream_executor import StreamCallbacks
    from myrm_agent_harness.core.security.types import SecurityConfig

logger = get_agent_logger(__name__)

__all__ = [
    "bind_run_mcp",
    "bind_run_security",
    "child_run_scope",
    "effective_round_budget",
    "ephemeral_run_scope",
    "extract_query_text",
    "graph_recursion_limit",
    "init_usage_ledger",
    "isolated_run_guards",
    "pop_checkpoint_incompatible_merged_context",
    "release_child_run_state",
    "reset_all_guards",
    "schedule_post_run_idle_tasks",
]

_background_tasks: set[asyncio.Task[object]] = set()


def _fire_and_forget(coro: Coroutine[object, object, object]) -> None:
    """Schedule a coroutine as a background task without risk of GC collection."""
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


# LangGraph counts Pregel steps. A bare model/tools loop spends two on a round, one for the model node and
# one for the tools node; every middleware hook that runs before or after the model call is a node of its
# own and spends one more. A run's budget is counted in rounds and turned into a step limit for the graph
# it actually runs on: the default middleware chain spends 22 steps a round, so a budget of 16 rounds
# written as 32 steps allowed one.
_BARE_LOOP_STEPS = 2
_UNCONFIGURED_ROUNDS = 150
_ROUND_HOOK_NODES = (".before_model", ".after_model")
_RUN_HOOK_NODES = (".before_agent", ".after_agent")
# Safety-fuse headroom above the user round budget B:
# 1 closing round + (CompletionGuard default max_rejections=3 + 1 final pass) = 5 rounds.
# Defined right beside ``effective_round_budget`` (G5) so budget and fuse headroom share one source of truth.
_COMPLETION_GUARD_MAX_REJECTIONS = 3
CLOSING_FUSE_EXTRA_ROUNDS = 1 + (_COMPLETION_GUARD_MAX_REJECTIONS + 1)


def effective_round_budget(config: object) -> int:
    """How many model rounds a run may take.

    The configured ``recursion_limit`` states the budget as the steps of a bare model/tools loop,
    two a round (the builders map ``max_iterations * 2`` and ``max_turns * 2`` onto it), so a positive
    value is read as that many rounds halved: raising it would silently override what the operator
    set. The default covers only a configuration that never chose one.

    ``graph_recursion_limit`` turns the rounds into the graph's step limit and ``LoopGuard`` derives
    its warn/critical nudge rounds from the same rounds, so both must come from this number.
    """
    configured = getattr(config, "recursion_limit", None)
    if isinstance(configured, int) and configured > 0:
        return max(1, configured // _BARE_LOOP_STEPS)
    return _UNCONFIGURED_ROUNDS


def graph_recursion_limit(round_budget: int, graph: object) -> int:
    """The safety-fuse step limit for ``graph`` under a ``round_budget`` run.

    A round costs the graph's model and tools nodes plus every ``before_model`` / ``after_model`` hook
    node LangChain made for its middlewares; the ``before_agent`` / ``after_agent`` hook nodes run once
    per run. ``IterationClosingMiddleware`` handles budget exhaustion proactively at ``round_budget``;
    the graph step limit adds ``CLOSING_FUSE_EXTRA_ROUNDS`` (1 closing round + CompletionGuard rejection
    margin) so the proactive closing path finishes without tripping ``GraphRecursionError``.
    """
    names = [name for name in getattr(graph, "nodes", ()) if isinstance(name, str)]
    per_round = _BARE_LOOP_STEPS + sum(name.endswith(_ROUND_HOOK_NODES) for name in names)
    per_run = sum(name.endswith(_RUN_HOOK_NODES) for name in names)
    return (round_budget + CLOSING_FUSE_EXTRA_ROUNDS) * per_round + per_run


def bind_run_mcp(skills: McpSkillSet, safety: McpToolSafety) -> None:
    """Bind the MCP skills and MCP tool safety records of the run's agent.

    The approval stages read a script's tools from the skills its bash tool runs them from, and the schedulers and
    guards read the record of each tool from the safety set. LangGraph runs each tool call in a copy of the context,
    so both are bound before the graph starts: a value set inside a call would be dropped with the copy.
    """
    mcp_skills_var.set(skills)
    mcp_tool_safety_var.set(safety)


def bind_run_security(security: SecurityConfig) -> None:
    """Bind a run's security config and open the run's directory grants.

    The grants are one object every graph node shares: the roots the policy declares plus the session grants the host
    seeded, so a grant made in one node is seen by the next (a rebound ContextVar would not be).
    """
    from myrm_agent_harness.agent.middlewares.approval import set_security_config

    set_security_config(security)
    open_access_grants(security.path_policy.access_roots)


def reset_all_guards(
    *,
    is_resume: bool = False,
    round_budget: int = DEFAULT_ROUND_BUDGET,
    unattended_mode: bool = False,
) -> None:
    """Reset all per-request guard state before a new agent run.

    Args:
        is_resume: When ``True`` (approval-resume flow), preserve error
            signature counters in LoopGuard so that cross-resume loops
            are still detected.
        round_budget: Model rounds the run may take, forwarded to
            LoopGuard for dynamic budget threshold calculation.
        unattended_mode: When ``True``, enables strict runaway loop circuit breaker
            for background/unattended agent executions, and keeps the run's credential
            taints out of the session store (an unattended session key names a job or a
            task that every execution reuses, so executions must not inherit each other's).
    """
    from myrm_agent_harness.agent.middlewares._session_context import (
        reset_terminal_errors,
    )
    from myrm_agent_harness.agent.middlewares.approval import reset_denial_counter
    from myrm_agent_harness.agent.middlewares.completion import (
        reset_completion_guard,
    )
    from myrm_agent_harness.agent.middlewares.iteration_closing_middleware import (
        reset_iteration_closing_state,
    )
    from myrm_agent_harness.agent.middlewares.plan_confirm_middleware import (
        reset_plan_confirm_state,
    )
    from myrm_agent_harness.agent.middlewares.replan_middleware import (
        reset_replan_attempts,
    )
    from myrm_agent_harness.agent.middlewares.tooling.tool_interceptor_middleware import (
        reset_loop_guard,
    )
    from myrm_agent_harness.agent.security.audit import reset_audit_log
    from myrm_agent_harness.agent.security.guards.context_budget import (
        reset_context_budget_guard,
    )
    from myrm_agent_harness.agent.security.guards.privacy_tracker import (
        reset_privacy_tracker,
    )
    from myrm_agent_harness.agent.security.guards.taint_tracker import (
        reset_taint_tracker,
    )
    from myrm_agent_harness.agent.security.guards.tool_turn_budget_guard import (
        reset_tool_turn_budget_guard,
    )

    reset_loop_guard(
        is_resume=is_resume,
        round_budget=round_budget,
        unattended_mode=unattended_mode,
    )
    reset_iteration_closing_state(round_budget=round_budget)
    reset_tool_turn_budget_guard()
    reset_context_budget_guard(is_resume=is_resume)
    reset_replan_attempts()
    reset_plan_confirm_state()
    reset_terminal_errors()
    reset_denial_counter()
    reset_completion_guard()
    reset_taint_tracker(persist_session=not unattended_mode)
    reset_audit_log()
    reset_privacy_tracker()

    # Open the per-run store the human's approval notes are handed over in: a gate stashes the
    # note it read from the answer, the tool-call middleware claims it after the tool returned.
    from myrm_agent_harness.core.context_vars import publish_approval_notes, publish_approved_script_calls

    publish_approval_notes()
    publish_approved_script_calls()


@contextmanager
def isolated_run_guards(scope_key: str) -> Iterator[None]:
    """Run a nested agent on per-run guards of its own, handing the caller's back as they were.

    A run starts by resetting the guards it finds, in place. A nested run that shared its caller's would
    erase the caller's tool-call history, turn and context budgets, terminal errors and the
    completion guard's turn state; nested runs that overlap would also count each other's tool calls as their
    own. The nested run's loop guard is filed in the session registry under ``scope_key``.

    A nested run opens grants of its own (the policy it runs under names its own roots) and binds the MCP skills
    and tool safety records of its own agent; the caller's are bound back when it ends. Keep in step with
    ``reset_all_guards``: a guard that resets in place needs its isolated counterpart here.
    """
    from myrm_agent_harness.agent.middlewares._session_context import isolated_terminal_errors
    from myrm_agent_harness.agent.middlewares.completion.completion_guard.state import isolated_run_state
    from myrm_agent_harness.agent.middlewares.iteration_closing_middleware import isolated_iteration_closing_state
    from myrm_agent_harness.agent.middlewares.tooling.tool_interceptor_middleware import child_loop_guard
    from myrm_agent_harness.agent.security.guards.context_budget import isolated_context_budget_guard
    from myrm_agent_harness.agent.security.guards.tool_turn_budget_guard import isolated_tool_turn_budget_guard

    with ExitStack() as scope:
        scope.enter_context(child_loop_guard(scope_key))
        scope.enter_context(isolated_iteration_closing_state())
        scope.enter_context(isolated_tool_turn_budget_guard())
        scope.enter_context(isolated_context_budget_guard())
        scope.enter_context(isolated_terminal_errors())
        scope.enter_context(isolated_run_state(scope_key))
        scope.enter_context(scoped_value(access_grants_var, access_grants_var.get()))
        scope.enter_context(scoped_value(approved_script_calls_var, approved_script_calls_var.get()))
        scope.enter_context(scoped_value(mcp_skills_var, mcp_skills_var.get()))
        scope.enter_context(scoped_value(mcp_tool_safety_var, mcp_tool_safety_var.get()))
        yield


@contextmanager
def child_run_scope(task_id: str) -> Iterator[None]:
    """Run a child agent inline, as a sub-agent under its own session, without touching its parent's run.

    The child runs inside its parent's delegating tool call, so it gets the isolated guards of
    ``isolated_run_guards``, the approval session ``task_id`` and the subagent markers. When it ends the
    parent's guards are back as they were, with the session, turn and subagent markers the child's run rebinds.
    """
    from myrm_agent_harness.agent.middlewares._session_context import (
        get_is_subagent,
        get_subagent_task_id,
        set_is_subagent,
        set_subagent_task_id,
    )

    was_subagent, parent_task_id = get_is_subagent(), get_subagent_task_id()
    with scoped_value(approval_session_var, task_id), isolated_run_guards(task_id):
        set_is_subagent(True)
        set_subagent_task_id(task_id)
        try:
            yield
        finally:
            set_is_subagent(was_subagent)
            set_subagent_task_id(parent_task_id)


@contextmanager
def ephemeral_run_scope(scope_key: str) -> Iterator[None]:
    """``isolated_run_guards`` for a nested run that keeps its caller's identity and is never resumed.

    The run stays under the caller's approval session and does not become a sub-agent; an orchestrator-owned
    nested run is such a run. Nothing will resume it, so the loop guard filed for it is dropped when the block ends,
    however it ends.
    """
    try:
        with isolated_run_guards(scope_key):
            yield
    finally:
        release_child_run_state(scope_key)


def release_child_run_state(task_id: str) -> None:
    """Drop what a finished child's session kept; a child that paused for approval keeps it for its resume."""
    from myrm_agent_harness.agent.middlewares.tooling.tool_interceptor_middleware import discard_session_loop_guard

    discard_session_loop_guard(task_id)


def extract_query_text(query: object) -> str:
    """Extract a human-readable query string from various input types."""
    from langgraph.types import Command

    if isinstance(query, Command):
        return f"Resume: {query.resume if hasattr(query, 'resume') else 'unknown'}"
    if isinstance(query, str):
        return query
    if isinstance(query, list):
        return next(
            (p.get("text", "") for p in query if isinstance(p, dict) and p.get("type") == "text"),
            "",
        )
    return str(query)


def schedule_post_run_idle_tasks(merged_context: dict[str, object]) -> None:
    """Enqueue background idle tasks after a successful agent run."""
    session_id = str(merged_context.get("session_id", ""))
    storage_root = str(merged_context.get("workspaces_storage_root", ""))

    if not (session_id and storage_root):
        return

    from myrm_agent_harness.agent.background_worker.idle_tasks import (
        run_pending_idle_tasks,
    )
    from myrm_agent_harness.agent.background_worker.idle_worker import (
        schedule_idle_task,
    )
    from myrm_agent_harness.agent.background_worker.registry import (
        get_idle_task_registry,
    )

    registry = get_idle_task_registry(storage_root)
    try:
        chat_id = str(merged_context.get("chat_id", ""))

        _fire_and_forget(registry.enqueue(session_id, "cognitive_consolidation", {}))
        if chat_id:
            _fire_and_forget(registry.enqueue(session_id, "context_compaction", {"chat_id": chat_id}))
        schedule_idle_task(
            session_id,
            lambda: run_pending_idle_tasks(session_id, registry),
            delay_seconds=60,
        )
    except Exception as exc:
        logger.error("Failed to schedule idle task for %s: %s", session_id, exc)


def init_usage_ledger(context: dict[str, object] | None) -> None:
    """Attach a ``UsageLedger`` to the current request scope."""
    if not context:
        return
    workspace_path = context.get("workspace_path")
    if not workspace_path:
        return
    try:
        from pathlib import Path

        from myrm_agent_harness.utils.token_economics.usage_ledger import UsageLedger

        session_dir = Path(str(workspace_path))
        set_usage_ledger(UsageLedger(session_dir=session_dir))
    except Exception:
        logger.debug("Failed to initialize UsageLedger", exc_info=True)


_CHECKPOINT_INCOMPATIBLE_CONTEXT_KEYS: tuple[str, ...] = (
    "goal_provider",
    "on_goal_terminal",
    "on_loop_restart",
    "on_goal_hold",
    "file_content_reader",
)


def pop_checkpoint_incompatible_merged_context(
    merged_context: dict[str, object],
) -> StreamCallbacks:
    """Strip non-serializable callbacks before LangGraph checkpoint persistence.

    The host supplies the callbacks through the untyped run context; the result is typed as the ``StreamContext``
    fields they feed, which is the contract a host callback has to meet.
    """
    stripped: dict[str, object] = {}
    for key in _CHECKPOINT_INCOMPATIBLE_CONTEXT_KEYS:
        if key in merged_context:
            stripped[key] = merged_context.pop(key)
    return cast("StreamCallbacks", stripped)
