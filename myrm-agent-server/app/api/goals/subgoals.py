"""Goal subgoal HTTP API endpoints.

[INPUT]
- app.services.agent.goals.goal_registry::GoalRegistry (POS: Resolves a session's goal provider, storage-backed between turns)
- app.api.goals.guards::control_lock, goal_write_errors, load_named_goal, require_open_goal, state_conflict (POS: the goal a request names, its 409 refusals and the per-session ordering of writes)
- app.api.goals.schemas::SubgoalAddRequest (POS: body of the add endpoint)
- app.services.risk.refusal::reject_if_risky (POS: Refuses text a risk rule holds, before an agent reads it)

[OUTPUT]
- subgoals_router: APIRouter for adding, removing and clearing the subgoals of a goal

[POS]
Every endpoint names the goal it was made for (`goal_id`). A subgoal is removed by its position plus the `created_at`
the client saw there, so a list that changed since (another client added or removed one) is a 409 instead of
a different subgoal being removed.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.services.agent.goals.goal_registry import GoalRegistry
from app.services.risk.refusal import reject_if_risky

from .guards import control_lock, goal_write_errors, load_named_goal, require_open_goal, state_conflict
from .schemas import SubgoalAddRequest

subgoals_router = APIRouter()


@subgoals_router.post("/{session_id}/subgoals")
async def add_goal_subgoal(session_id: str, request: SubgoalAddRequest) -> dict[str, object]:
    """Add a subgoal to the goal the request names."""
    await reject_if_risky(request.text, session_id=session_id)
    provider = GoalRegistry.resolve_provider(session_id)
    async with control_lock(session_id):
        goal = await load_named_goal(provider, session_id, request.goal_id)
        require_open_goal(goal)
        with goal_write_errors("Failed to add subgoal"):
            subgoal = await provider.add_subgoal(goal.goal_id, request.text)
    return {"status": "success", "subgoal": subgoal}


@subgoals_router.delete("/{session_id}/subgoals/{index}")
async def remove_goal_subgoal(session_id: str, index: int, goal_id: str, created_at: str) -> dict[str, object]:
    """Remove the subgoal at `index` of the named goal, provided it is still the one added at `created_at`."""
    provider = GoalRegistry.resolve_provider(session_id)
    async with control_lock(session_id):
        goal = await load_named_goal(provider, session_id, goal_id)
        require_open_goal(goal)
        subgoals = goal.subgoals or []
        if not 0 <= index < len(subgoals) or subgoals[index].get("created_at") != created_at:
            raise state_conflict("The subgoal list changed")
        with goal_write_errors("Failed to remove subgoal"):
            removed = await provider.remove_subgoal(goal.goal_id, index)
    return {"status": "success", "removed": removed}


@subgoals_router.delete("/{session_id}/subgoals")
async def clear_goal_subgoals(session_id: str, goal_id: str) -> dict[str, object]:
    """Clear all subgoals of the named goal."""
    provider = GoalRegistry.resolve_provider(session_id)
    async with control_lock(session_id):
        goal = await load_named_goal(provider, session_id, goal_id)
        require_open_goal(goal)
        with goal_write_errors("Failed to clear subgoals"):
            count = await provider.clear_subgoals(goal.goal_id)
    return {"status": "success", "cleared_count": count}
