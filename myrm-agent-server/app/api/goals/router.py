"""Goal HTTP API endpoints.

[INPUT]
- app.services.agent.goals.goal_registry::GoalRegistry (POS: Resolves a session's goal provider, storage-backed between turns)
- app.services.agent.goals.goal_controls::NON_TERMINAL_GOAL_STATUSES, GoalControl, ControlVerdict, judge_control (POS: Goal control table shared with IM)
- app.api.goals.controls::apply_control (POS: the writes behind each control)
- app.api.goals.guards (POS: the goal a request names, its 409 refusals and the per-session ordering of writes)
- app.api.goals.schemas (POS: request/response bodies of the endpoints)
- app.api.dependencies::require_safe_path_ids (POS: Router-level guard answering 404 for a path parameter outside the safe id charset)
- app.services.risk.refusal::reject_if_risky (POS: Refuses text a risk rule holds, before an agent reads it)

[OUTPUT]
- router: APIRouter for goal endpoints.

[POS]
Provides HTTP endpoints for the frontend to pause, resume, and clear goals. A control or budget top-up names the goal
it was made for and is judged against that goal's status: a goal that is gone, replaced or in a status the control does
not start from is a 409 that writes nothing, and a goal already where the control leads is a success that writes
nothing. Resume puts the goal back to work, or is refused (409) while the turn a pause stopped is still winding down.
A path parameter outside the safe id charset is a 404 on every route that carries one, before the handler runs.
"""

import logging
from typing import TYPE_CHECKING, Annotated, cast

from fastapi import APIRouter, Depends, HTTPException
from langchain_core.language_models import BaseChatModel
from myrm_agent_harness.core.features import get_features

from app.api.dependencies import get_optional_llm_for_user, require_safe_path_ids
from app.services.agent.goals.goal_controls import (
    NON_TERMINAL_GOAL_STATUSES,
    ControlVerdict,
    GoalControl,
    judge_control,
)
from app.services.agent.goals.goal_registry import GoalRegistry
from app.services.risk.refusal import reject_if_risky

from .constraints import (
    ConstraintsUpdateRequest,
    ObjectiveUpdateRequest,
    constraints_router,
    get_goal_constraints,
    update_goal_constraints,
    update_goal_objective,
)
from .controls import apply_control
from .guards import control_lock, goal_write_errors, load_named_goal, require_open_goal, state_conflict
from .plan import get_goal_plan, plan_router
from .queue import QueueReorderRequest, get_goal_queue, queue_router
from .schemas import (
    GoalBudgetUpdateRequest,
    GoalDraftRequest,
    GoalDraftResponse,
    GoalStatusUpdateRequest,
)
from .subgoals import subgoals_router

if TYPE_CHECKING:
    from myrm_agent_harness.agent.goals.types import Goal

logger = logging.getLogger(__name__)


def verify_goals_enabled() -> None:
    feature_set = get_features()
    if not feature_set.enabled("goals_system"):
        raise HTTPException(status_code=403, detail="Goals system is disabled via Feature Gate")


router = APIRouter(
    prefix="/goals",
    tags=["goals"],
    dependencies=[Depends(verify_goals_enabled), Depends(require_safe_path_ids)],
)
router.include_router(plan_router)
router.include_router(queue_router)
router.include_router(constraints_router)
router.include_router(subgoals_router)


def _serialize_goal(goal: "Goal") -> dict[str, object]:
    return {
        "goal_id": goal.goal_id,
        "session_id": goal.session_id,
        "objective": goal.objective,
        "status": goal.status.value,
        "tokens_used": goal.tokens_used,
        "created_at": goal.created_at.isoformat(),
    }


@router.get("/active")
async def list_active_goals() -> dict[str, object]:
    """List all non-terminal goals across all sessions from in-memory GoalRegistry."""
    results: list[dict[str, object]] = []

    with GoalRegistry._lock:
        session_ids = list(GoalRegistry._providers.keys())

    for sid in session_ids:
        provider = GoalRegistry.get_provider(sid)
        if not provider:
            continue
        try:
            goal = await provider.get_latest_goal(sid)
            if goal and goal.status in NON_TERMINAL_GOAL_STATUSES:
                results.append(_serialize_goal(goal))
        except Exception as e:
            logger.warning("Failed to get goal for session %s: %s", sid, e)

    return {"goals": results, "count": len(results)}


@router.get("/{session_id}/status")
async def get_goal_status(session_id: str) -> dict[str, object]:
    """Get the current active goal for a session."""
    provider = GoalRegistry.resolve_provider(session_id)

    goal = await provider.get_latest_goal(session_id)
    if not goal:
        return {"goal": None}

    result = goal.to_dict()
    pause_reason = goal.metadata.get("pause_reason")
    if pause_reason:
        result["reason"] = pause_reason
    wait_reason = goal.metadata.get("wait_reason")
    if wait_reason:
        result["wait_reason"] = wait_reason
    deliverables = goal.metadata.get("deliverables")
    if deliverables:
        result["deliverables"] = deliverables
    return {"goal": result}


@router.post("/{session_id}/status")
async def update_goal_status(session_id: str, request: GoalStatusUpdateRequest) -> dict[str, str]:
    """Apply a control to the goal the request names; a goal the control does not fit is a 409 and stays as it is."""
    if request.action is GoalControl.REJECT:
        # The note is the feedback the client sends to the agent as soon as the goal is back at work: a note a risk rule
        # holds keeps the goal in review, so the feedback is not lost to a goal that carries on without it.
        await reject_if_risky(request.note, session_id=session_id)
    provider = GoalRegistry.resolve_provider(session_id)

    async with control_lock(session_id):
        goal = await load_named_goal(provider, session_id, request.goal_id)
        verdict = judge_control(request.action, goal.status)
        if verdict is ControlVerdict.REFUSE:
            raise state_conflict(f"Goal is {goal.status.value}; {request.action.value} does not apply")
        with goal_write_errors("Goal action failed"):
            if verdict is ControlVerdict.APPLY:
                await apply_control(provider, session_id, goal, request)
            updated = await provider.get_goal(goal.goal_id)

    return {
        "status": "success",
        "goal_id": goal.goal_id,
        "new_status": updated.status.value if updated else "unknown",
    }


@router.post("/draft", response_model=GoalDraftResponse)
async def draft_goal(
    request: GoalDraftRequest,
    llm: Annotated[BaseChatModel, Depends(get_optional_llm_for_user)],
) -> GoalDraftResponse:
    """Generate draft constraints and acceptance criteria for a goal objective."""
    from app.services.agent.goals.goal_draft import draft_goal_spec

    await reject_if_risky(request.objective)
    try:
        spec = await draft_goal_spec(
            llm,
            request.objective,
            locale=request.locale,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error("Goal draft generation failed: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to generate goal draft") from e

    return GoalDraftResponse(
        constraints=list(cast("list[str]", spec.get("constraints", []))),
        acceptance_criteria=list(cast("list[dict[str, object]]", spec.get("acceptance_criteria", []))),
        ui_summary=str(spec.get("ui_summary", "")),
    )


@router.post("/{session_id}/budget")
async def update_goal_budget(session_id: str, request: GoalBudgetUpdateRequest) -> dict[str, object]:
    """Add tokens to the budget of the goal the request names."""
    if request.additional_tokens <= 0:
        raise HTTPException(status_code=400, detail="Additional tokens must be positive")
    provider = GoalRegistry.resolve_provider(session_id)

    async with control_lock(session_id):
        goal = await load_named_goal(provider, session_id, request.goal_id)
        require_open_goal(goal)
        with goal_write_errors("Failed to update goal budget"):
            updated_goal = await provider.update_budget(goal.goal_id, request.additional_tokens)

    return {
        "status": "success",
        "goal_id": updated_goal.goal_id,
        "new_budget": (
            {
                "max_tokens": updated_goal.budget.max_tokens,
                "max_usd": updated_goal.budget.max_usd,
                "max_time_seconds": updated_goal.budget.max_time_seconds,
                "max_turns": updated_goal.budget.max_turns,
                "convergence_window": updated_goal.budget.convergence_window,
                "loop_on_pause": updated_goal.budget.loop_on_pause,
                "max_loop_restarts": updated_goal.budget.max_loop_restarts,
            }
            if updated_goal.budget
            else None
        ),
    }


__all__ = [
    "ConstraintsUpdateRequest",
    "GoalBudgetUpdateRequest",
    "GoalDraftRequest",
    "GoalDraftResponse",
    "GoalStatusUpdateRequest",
    "ObjectiveUpdateRequest",
    "QueueReorderRequest",
    "get_goal_constraints",
    "get_goal_plan",
    "get_goal_queue",
    "router",
    "update_goal_budget",
    "update_goal_constraints",
    "update_goal_objective",
]
