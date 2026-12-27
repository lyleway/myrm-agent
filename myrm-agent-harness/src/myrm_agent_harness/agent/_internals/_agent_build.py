"""Agent build utilities — middleware chain, tool registry, tool building.

[INPUT]
- agent.middlewares (POS: Various middleware implementations)
- agent.middlewares.completion.completion_guard.capabilities::capabilities_of (POS: what the run can do, read from its registry and policy, so the completion guard demands only what the run could meet)
- agent.tool_management (POS: ToolRegistry, ToolSource)

[OUTPUT]
- build_middlewares: Build the full middleware chain for a BaseAgent.
- create_registry: Create a fresh ToolRegistry for one build cycle (refuses built-in meta tools under ``no_builtin_tools``).
- build_tools: Build the resolved tool list via ToolRegistry.
- emit_tools_snapshot: Return Turn1-bound tools for GUI availability view.

[POS]
Agent build utilities — middleware chain construction, tool registry, tool building.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from langchain.agents.middleware import ToolCallLimitMiddleware
from langchain_core.tools import BaseTool

from myrm_agent_harness.agent.middlewares import (
    debug_logger_middleware,
    tool_interceptor_middleware,
)
from myrm_agent_harness.agent.middlewares.approval import ApprovalEvaluationMiddleware, ToolApprovalMiddleware
from myrm_agent_harness.agent.middlewares.completion import CompletionGuard
from myrm_agent_harness.agent.middlewares.completion.completion_guard.capabilities import capabilities_of
from myrm_agent_harness.agent.middlewares.concurrency.tool_conflict_gate import (
    ToolConflictGateMiddleware,
)
from myrm_agent_harness.agent.middlewares.model_call_cancel import ModelCallCancelMiddleware
from myrm_agent_harness.agent.middlewares.parallel_tool_calls import ParallelToolCallsMiddleware
from myrm_agent_harness.agent.middlewares.request_view_guard_middleware import RequestViewGuardMiddleware
from myrm_agent_harness.agent.middlewares.security.canary_middleware import CanaryMiddleware
from myrm_agent_harness.agent.middlewares.security.security_boundary_middleware import (
    SecurityBoundaryMiddleware,
)
from myrm_agent_harness.agent.middlewares.security.security_guardrail_middleware import (
    SecurityGuardrailMiddleware,
)
from myrm_agent_harness.agent.middlewares.session_access_middleware import (
    SessionAccessMiddleware,
)
from myrm_agent_harness.agent.middlewares.thinking_replay_guard_middleware import ThinkingReplayGuardMiddleware
from myrm_agent_harness.agent.middlewares.tooling.dangling_tool_call_middleware import (
    dangling_tool_call_middleware,
)
from myrm_agent_harness.agent.middlewares.tooling.stringified_json_args import (
    stringified_json_args_middleware,
)
from myrm_agent_harness.agent.middlewares.tooling.tool_history_hygiene import (
    tool_history_hygiene_middleware,
)
from myrm_agent_harness.agent.streaming.utils import normalize_tool_names
from myrm_agent_harness.agent.tool_management import ToolRegistry, ToolSource
from myrm_agent_harness.utils.logger_utils import get_agent_logger

if TYPE_CHECKING:
    from collections.abc import Sequence

    from myrm_agent_harness.agent.meta_tools.progress.schemas import TodoStore
    from myrm_agent_harness.agent.types import EngineParams

logger = get_agent_logger(__name__)

__all__ = ["build_middlewares", "build_tools", "create_registry", "emit_tools_snapshot"]


def build_middlewares(
    registry: ToolRegistry,
    user_middlewares: Sequence[object],
    engine_params: EngineParams | None = None,
) -> list[Any]:
    """Build the full middleware chain for a BaseAgent.

    The ordering matters: model-call-cancel -> dedup -> dangling -> conflict-gate ->
    interceptor -> guidance-delivery -> path-pin-guard -> approval -> approval-evaluation -> clarification-guard ->
    completion -> progress -> goal-focus -> replan -> call-limits -> budget -> security -> user ->
    completion-directive -> skill-attenuation -> json-args -> iteration-closing ->
    parallel-tool-calls (only when the engine sets it) -> view-guard -> debug.
    The first middleware wraps every later model-call wrapper, so model-call-cancel sits first to cut a model request
    that is still in flight, retries and backoff waits of the wrappers inside it included, the moment the run is stopped.
    LangChain runs the ``after_model`` hooks from the last middleware to the first, so a model
    response meets the completion guard first, the clarification guard next, then the evaluation
    of the tool calls and last the approval that may ask the user: a call the guards hold back or
    strip is never put to the user for approval, and the evaluation sits in a node of its own
    because an approval pause re-runs the node that asked, so whatever it did before asking would
    be done twice.
    The conflict gate sits outside the interceptor so a call's timeout does not run down while it waits for
    the calls it must not overlap, and in front of every other wrapper of tool calls so that every call of a
    model message reaches it: a call another wrapper answered first would never arrive, and the calls ordered
    behind it would wait out the arrival grace. The path-pin guard sits behind the gate, next to the tool: every call
    that must run before it has finished when it looks, so a link an earlier call of the message made is visible to it.
    SkillAttenuationMiddleware resolves dynamic tools in its
    awrap_tool_call, and the json-args middleware sits behind it so the tool it reads the schema of is the tool that
    will run; the completion directive sits innermost of the middlewares that rewrite the request, so the others
    append to the user's own message. The parallel-tool-calls setting goes on last of the model-call
    wrappers, so it is judged on the tool list the model is bound to. The view guard sits behind every wrapper that
    rewrites the request and only reads it, so the message list it records is the one the model receives; the debug
    logger stays last and prints that same list.
    """
    from myrm_agent_harness.agent.middlewares.approval.guidance_delivery import (
        approval_guidance_delivery,
    )
    from myrm_agent_harness.agent.middlewares.approval.path_pin_guard import path_pin_guard
    from myrm_agent_harness.agent.middlewares.clarification_guard_middleware import (
        ClarificationGuardMiddleware,
    )
    from myrm_agent_harness.agent.middlewares.completion.completion_guard.directive_middleware import (
        CompletionDirectiveMiddleware,
    )
    from myrm_agent_harness.agent.middlewares.goal_focus_middleware import (
        goal_focus_middleware,
    )
    from myrm_agent_harness.agent.middlewares.iteration_closing_middleware import (
        IterationClosingMiddleware,
    )
    from myrm_agent_harness.agent.middlewares.progress_middleware import (
        progress_middleware,
    )
    from myrm_agent_harness.agent.middlewares.replan_middleware import ReplanMiddleware
    from myrm_agent_harness.agent.middlewares.tooling.skill_attenuation_middleware import (
        SkillAttenuationMiddleware,
    )
    from myrm_agent_harness.agent.types import EngineParams as _EngineParams
    from myrm_agent_harness.utils.token_economics.budget_boundary_middleware import (
        BudgetBoundaryMiddleware,
    )

    params = engine_params or _EngineParams()

    capabilities = capabilities_of(registry)

    middlewares: list[object] = [
        ModelCallCancelMiddleware(),
        tool_history_hygiene_middleware,
        dangling_tool_call_middleware,
        ToolConflictGateMiddleware(),
        tool_interceptor_middleware,
        approval_guidance_delivery,
        path_pin_guard,
        ToolApprovalMiddleware(),
        ApprovalEvaluationMiddleware(),
        ClarificationGuardMiddleware(),
        CompletionGuard(capabilities=capabilities),
    ]

    async def get_current_todos(workspace_root: str | None = None) -> TodoStore | None:
        if not workspace_root or not capabilities.keeps_todo_list():
            return None
        try:
            from myrm_agent_harness.agent.meta_tools.progress.storage import (
                read_todos_sync_from_workspace,
            )

            return read_todos_sync_from_workspace(workspace_root)
        except Exception as e:
            logger.warning("Failed to load todos for middleware: %s", e)
            return None

    middlewares.append(progress_middleware(get_current_todos))
    middlewares.append(goal_focus_middleware())

    if params.enable_replan:
        middlewares.append(ReplanMiddleware(max_attempts=params.max_replan_attempts))

    if params.max_tool_calls is not None:
        middlewares.append(ToolCallLimitMiddleware(run_limit=params.max_tool_calls, exit_behavior="continue"))
    if params.max_bash_calls is not None:
        middlewares.append(
            ToolCallLimitMiddleware(
                tool_name="bash_code_execute_tool",
                run_limit=params.max_bash_calls,
                exit_behavior="continue",
            )
        )
    middlewares.extend(
        [
            BudgetBoundaryMiddleware(),
            SecurityBoundaryMiddleware(),
            CanaryMiddleware(),
            SessionAccessMiddleware(registry),
            SecurityGuardrailMiddleware(),
        ]
    )

    middlewares.extend(user_middlewares)
    middlewares.append(CompletionDirectiveMiddleware())
    middlewares.append(SkillAttenuationMiddleware(registry))
    middlewares.append(stringified_json_args_middleware)
    middlewares.append(IterationClosingMiddleware())
    if params.enable_parallel_tool_calls is not None:
        middlewares.append(ParallelToolCallsMiddleware(params.enable_parallel_tool_calls))
    middlewares.append(ThinkingReplayGuardMiddleware())
    middlewares.append(RequestViewGuardMiddleware())
    middlewares.append(debug_logger_middleware)

    return middlewares


def create_registry(*, no_builtin_tools: bool = False) -> ToolRegistry:
    """Create a fresh ToolRegistry for one build cycle.

    With ``no_builtin_tools`` the registry refuses the built-in meta tools, so the host's own tools are the whole
    action space of every graph the agent builds from it.
    """
    if no_builtin_tools:
        logger.info("no_builtin_tools is enabled: built-in meta tools are excluded from action space")
    return ToolRegistry(no_builtin_tools=no_builtin_tools)


def _weave_dynamic_schemas(resolved_tools: list[BaseTool]) -> list[BaseTool]:
    """Dynamically modify tool schemas based on the available tools context.

    This is the "Schema Weaver" anti-hallucination mechanism.
    If a tool implements `dynamic_schema_modifier(available_names)`, it can return
    a new BaseTool copy with stripped out cross-references (e.g. removing
    'prefer web_search_tool' when web_search_tool is disabled by sandbox/quota).

    Note: Tools should typically use the `with_dynamic_hints` decorator from
    `myrm_agent_harness.agent.tool_management` instead of manually implementing
    the `dynamic_schema_modifier` hook to avoid string replacement fragility.
    """
    available_names = {t.name for t in resolved_tools}
    weaved_tools = []

    for tool in resolved_tools:
        schema_modifier = getattr(tool, "dynamic_schema_modifier", None)
        if callable(schema_modifier):
            try:
                modified_tool = schema_modifier(available_names)
                weaved_tools.append(modified_tool)
                continue
            except Exception as e:
                logger.warning(
                    f"Tool '{tool.name}' failed to run dynamic_schema_modifier: {e}. Falling back to original schema."
                )
        weaved_tools.append(tool)

    return weaved_tools


async def build_tools(
    registry: ToolRegistry,
    user_tools: list[BaseTool],
    cached_middlewares: Sequence[object] | None,
) -> list[BaseTool]:
    """Build the resolved tool list via ToolRegistry.

    Registers user tools first, then collects any tools exposed by
    middlewares (e.g. ``get_tools()``); an agent without a built middleware chain exposes none.
    """
    from myrm_agent_harness.agent.tool_management import ToolBindMode

    registry.register_many(
        normalize_tool_names(user_tools),
        source=ToolSource.USER,
    )

    for mw in cached_middlewares or ():
        get_tools = getattr(mw, "get_tools", None)
        if callable(get_tools):
            try:
                mw_tools = cast("Sequence[BaseTool]", get_tools())
                if mw_tools:
                    for t in mw_tools:
                        is_internal = t.name.startswith("_")
                        bind_mode = ToolBindMode.RUNTIME_ONLY if is_internal else ToolBindMode.TURN1
                        registry.register(t, source=ToolSource.MIDDLEWARE, bind_mode=bind_mode)
                    logger.info(
                        " Loaded %d tools from middleware: %s",
                        len(mw_tools),
                        mw.__class__.__name__,
                    )
            except Exception as exc:
                logger.warning(
                    "Failed to load tools from middleware %s: %s",
                    mw.__class__.__name__,
                    exc,
                )

    resolved_tools = registry.resolve()
    return _weave_dynamic_schemas(resolved_tools)


def emit_tools_snapshot(registry: ToolRegistry) -> list[dict[str, object]] | None:
    """Return Turn1-bound tools for GUI availability view.

    Excludes RUNTIME_ONLY entries, so the panel matches ``registry.resolve()`` (what the model can call on the
    current turn).
    """
    try:
        from myrm_agent_harness.agent.tool_management import ToolBindMode

        snapshots = registry.snapshot()
        turn1_snapshots = [s for s in snapshots if s.bind_mode == ToolBindMode.TURN1.value]
        if not turn1_snapshots:
            return None
        from dataclasses import asdict

        return [asdict(s) for s in turn1_snapshots]
    except Exception as exc:
        logger.warning("Failed to serialize tools snapshot: %s", exc)
        return None
