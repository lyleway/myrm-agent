"""Ending a goal's wait over HTTP puts the goal back to work, unless a turn already carries it."""

import uuid
from unittest.mock import AsyncMock, patch

import pytest

from app.services.agent.goals.goal_registry import GoalRegistry
from tests.api.goals.conftest import ControlCall


@pytest.mark.asyncio
async def test_unwait_starts_the_goal_turn(control: ControlCall, goal_stream_trigger: AsyncMock) -> None:
    session_id = f"test_session_unwait_{uuid.uuid4().hex}"
    provider = GoalRegistry.register(session_id)
    goal = await provider.create_goal(session_id, "CI Goal")
    await provider.enter_wait(goal.goal_id, reason="GitHub Actions running")

    goal_stream_trigger.assert_not_awaited()

    response = control(session_id, goal.goal_id, "unwait")

    assert response.status_code == 200
    assert response.json()["new_status"] == "active"
    goal_stream_trigger.assert_awaited_once()
    call = goal_stream_trigger.await_args
    assert call is not None
    assert call.args[0] == session_id


@pytest.mark.asyncio
async def test_unwait_leaves_the_goal_to_the_running_turn_when_the_session_is_busy(
    control: ControlCall, goal_stream_trigger: AsyncMock
) -> None:
    """A message the user sent while the goal waited already has a turn; it carries the goal on."""
    session_id = f"test_session_unwait_busy_{uuid.uuid4().hex}"
    provider = GoalRegistry.register(session_id)
    goal = await provider.create_goal(session_id, "CI Goal")
    await provider.enter_wait(goal.goal_id, reason="GitHub Actions running")

    with patch("app.services.agent.goals.goal_controls.can_start_goal_turn", return_value=False):
        response = control(session_id, goal.goal_id, "unwait")

    assert response.status_code == 200
    assert response.json()["new_status"] == "active"
    goal_stream_trigger.assert_not_awaited()
