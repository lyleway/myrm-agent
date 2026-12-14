"""A control is made for the goal a card shows: stale, repeated, mismatched and overlapping requests never touch another goal.

Each test reproduces a request a real client can send, with the goal state that makes it dangerous, and checks both
the answer and what the stored goals look like afterwards.
"""

from __future__ import annotations

import asyncio
import uuid
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from myrm_agent_harness.agent.goals.types import Goal, GoalStatus

from app.api.goals import guards
from app.services.agent.goals.goal_registry import GoalRegistry
from tests.api.goals.conftest import ControlCall

_CONFLICT = guards.STATE_CONFLICT_CODE


@pytest.fixture
def session_id() -> str:
    return f"goal-guards-{uuid.uuid4().hex[:8]}"


async def _create_goal(session_id: str, status: GoalStatus = GoalStatus.ACTIVE, objective: str = "Ship the report") -> Goal:
    provider = GoalRegistry.register(session_id)
    goal = await provider.create_goal(session_id, objective)
    if status is not goal.status:
        await provider.update_status(goal.goal_id, status)
    return goal


async def _status_of(session_id: str, goal: Goal) -> GoalStatus:
    stored = await GoalRegistry.resolve_provider(session_id).get_goal(goal.goal_id)
    assert stored is not None
    return stored.status


async def test_a_card_of_a_replaced_goal_cannot_pause_the_goal_that_replaced_it(control: ControlCall, session_id: str) -> None:
    old = await _create_goal(session_id, GoalStatus.CANCELLED, "Old objective")
    current = await _create_goal(session_id, objective="New objective")

    response = control(session_id, old.goal_id, "pause")

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == _CONFLICT
    assert await _status_of(session_id, current) is GoalStatus.ACTIVE
    assert await _status_of(session_id, old) is GoalStatus.CANCELLED


async def test_a_goal_that_is_not_in_review_cannot_be_approved(control: ControlCall, session_id: str) -> None:
    goal = await _create_goal(session_id)

    response = control(session_id, goal.goal_id, "approve")

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == _CONFLICT
    assert await _status_of(session_id, goal) is GoalStatus.ACTIVE


async def test_a_repeated_cancel_succeeds_and_a_finished_goal_refuses_the_rest(control: ControlCall, session_id: str) -> None:
    goal = await _create_goal(session_id)

    first = control(session_id, goal.goal_id, "cancel")
    second = control(session_id, goal.goal_id, "cancel")
    approve = control(session_id, goal.goal_id, "approve")

    assert (first.status_code, second.status_code) == (200, 200)
    assert second.json()["new_status"] == "cancelled"
    assert approve.status_code == 409
    assert await _status_of(session_id, goal) is GoalStatus.CANCELLED


@pytest.mark.parametrize(
    ("action", "status"),
    [("resume", GoalStatus.PAUSED), ("reject", GoalStatus.NEEDS_HUMAN_REVIEW), ("unwait", GoalStatus.WAIT)],
)
async def test_a_goal_cannot_become_active_while_another_goal_of_the_session_is_active(
    control: ControlCall, goal_stream_trigger: AsyncMock, session_id: str, action: str, status: GoalStatus
) -> None:
    sidelined = await _create_goal(session_id, status, "Sidelined objective")
    running = await _create_goal(session_id, objective="Running objective")
    assert running.status is GoalStatus.ACTIVE

    response = control(session_id, sidelined.goal_id, action)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == _CONFLICT
    assert await _status_of(session_id, sidelined) is status
    active = await GoalRegistry.resolve_provider(session_id).get_active_goal(session_id)
    assert active is not None
    assert active.goal_id == running.goal_id
    goal_stream_trigger.assert_not_awaited()


async def test_a_resume_that_arrives_twice_at_once_starts_one_turn(
    api: httpx.AsyncClient, goal_stream_trigger: AsyncMock, session_id: str
) -> None:
    goal = await _create_goal(session_id, GoalStatus.PAUSED)

    responses = await asyncio.gather(
        *(api.post(f"/api/v1/goals/{session_id}/status", json={"action": "resume", "goal_id": goal.goal_id}) for _ in range(5))
    )

    assert [response.status_code for response in responses] == [200] * 5
    assert {response.json()["new_status"] for response in responses} == {"active"}
    goal_stream_trigger.assert_awaited_once()


@pytest.mark.parametrize(
    ("failure", "status_code"),
    [(ValueError("Cannot change status of a terminal goal"), 409), (RuntimeError("storage unavailable"), 500)],
    ids=["goal_changed_under_the_write", "unexpected_failure"],
)
async def test_a_write_that_fails_is_a_conflict_or_a_server_error_never_a_silent_success(
    control: ControlCall, session_id: str, failure: Exception, status_code: int
) -> None:
    goal = await _create_goal(session_id)

    with patch("app.services.agent.goals.goal_registry.ServerGoalManager.update_status", AsyncMock(side_effect=failure)):
        response = control(session_id, goal.goal_id, "pause")

    assert response.status_code == status_code
    assert await _status_of(session_id, goal) is GoalStatus.ACTIVE


@pytest.mark.parametrize("goal_id", ["", "../escape", "goal-of-nobody"], ids=["empty", "traversal", "unknown"])
async def test_a_control_for_a_goal_this_session_does_not_have_is_not_found(
    control: ControlCall, session_id: str, goal_id: str
) -> None:
    await _create_goal(session_id)

    response = control(session_id, goal_id, "pause")

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == guards.NOT_FOUND_CODE


async def test_a_control_cannot_reach_the_goal_of_another_session(control: ControlCall, session_id: str) -> None:
    foreign = await _create_goal(f"{session_id}-other")
    await _create_goal(session_id)

    response = control(session_id, foreign.goal_id, "cancel")

    assert response.status_code == 404
    assert await _status_of(f"{session_id}-other", foreign) is GoalStatus.ACTIVE
