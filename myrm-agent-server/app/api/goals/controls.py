"""Effects of the goal controls behind `POST /goals/{session_id}/status`.

[INPUT]
- app.services.agent.goals.goal_controls::GoalControl, CONTROL_RULES, continue_resumed_goal, note_goal_resumed, stop_goal_turn, wait_for_stopped_turn (POS: the control table and the turn handling shared with IM)
- app.services.agent.goals.usage_limit_resume::resume_goal_after_usage_limit (POS: "retry now" of a goal waiting out a provider usage limit)
- app.api.goals.guards::state_conflict, goal_busy (POS: the 409 refusals)
- app.api.goals.schemas::GoalStatusUpdateRequest (POS: the request being carried out)

[OUTPUT]
- apply_control: carry out one control on a goal the caller judged fit for it

[POS]
The writes behind each control: a pause or cancel also stops the turn in flight, a resume first lets a stopped turn
wind down and then starts the turn that carries the goal on, and a usage-limit wait ends through the wake daemon.
Whether a control fits the goal's status is judged by the route (`judge_control`) before this runs.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from myrm_agent_harness.agent.goals.types import GoalStatus
from myrm_agent_harness.api.hooks import GOAL_WAIT_KIND_KEY, GOAL_WAIT_KIND_USAGE_LIMIT

from app.services.agent.goals.goal_controls import (
    CONTROL_RULES,
    GoalControl,
    continue_resumed_goal,
    note_goal_resumed,
    stop_goal_turn,
    wait_for_stopped_turn,
)

from .guards import goal_busy, state_conflict

if TYPE_CHECKING:
    from myrm_agent_harness.agent.goals.protocols import GoalProvider
    from myrm_agent_harness.agent.goals.types import Goal

    from .schemas import GoalStatusUpdateRequest


async def apply_control(provider: GoalProvider, session_id: str, goal: Goal, request: GoalStatusUpdateRequest) -> None:
    """Carry out `request.action` on `goal`, whose status the caller judged fit for it."""
    control = request.action
    # The session's active slot holds one goal: activating a second would leave the first running with nobody seeing it.
    if CONTROL_RULES[control].to is GoalStatus.ACTIVE and await provider.get_active_goal(session_id) is not None:
        raise state_conflict("Another goal of this session is running")

    goal_id = goal.goal_id
    match control:
        case GoalControl.PAUSE:
            await provider.update_status(goal_id, GoalStatus.PAUSED)
            if request.note:
                await provider.update_metadata(goal_id, {"pause_reason": request.note.strip()})
            stop_goal_turn(session_id, goal)
        case GoalControl.RESUME:
            if not await wait_for_stopped_turn(session_id):
                raise goal_busy("The goal's previous turn is still stopping; try again shortly")
            await provider.resume_goal(goal_id, reset_turns=True)
            note_goal_resumed(session_id)
            await continue_resumed_goal(session_id, provider, goal_id)
        case GoalControl.CANCEL:
            await provider.update_status(goal_id, GoalStatus.CANCELLED)
            stop_goal_turn(session_id, goal)
        case GoalControl.APPROVE:
            await provider.update_status(goal_id, GoalStatus.COMPLETE)
        case GoalControl.REJECT:
            await provider.reset_verification_retries(goal_id)
            await provider.update_status(goal_id, GoalStatus.ACTIVE)
        case GoalControl.WAIT:
            reason = (request.wait_reason or request.note or "Waiting for external process").strip()
            await provider.enter_wait(goal_id, reason=reason)
        case GoalControl.UNWAIT:
            await _end_wait(provider, session_id, goal)


async def _end_wait(provider: GoalProvider, session_id: str, goal: Goal) -> None:
    if goal.metadata.get(GOAL_WAIT_KIND_KEY) == GOAL_WAIT_KIND_USAGE_LIMIT:
        # A provider-limit wait belongs to the wake daemon: ending it here also disarms the daemon's scheduled wake.
        from app.services.agent.goals.usage_limit_resume import ResumeResult, resume_goal_after_usage_limit

        outcome = await resume_goal_after_usage_limit(session_id, goal.goal_id)
        if outcome is ResumeResult.BUSY:
            raise goal_busy("The session is running a turn; try again shortly")
        if outcome is ResumeResult.NOT_WAITING:
            raise state_conflict("Goal is no longer waiting for its usage limit")
        return
    await provider.exit_wait(goal.goal_id)
    await continue_resumed_goal(session_id, provider, goal.goal_id)
