"""Topping up a goal's budget over HTTP names the goal; only a goal that can still run takes the tokens."""

import uuid

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from myrm_agent_harness.agent.goals.types import GoalStatus

from app.services.agent.goals.goal_registry import GoalRegistry


@pytest.fixture
def session_id() -> str:
    return f"test_session_budget_{uuid.uuid4().hex}"


def _top_up(client: TestClient, session_id: str, goal_id: str, tokens: int) -> Response:
    return client.post(f"/api/v1/goals/{session_id}/budget", json={"goal_id": goal_id, "additional_tokens": tokens})


async def test_top_up_adds_to_the_goal_budget_each_time(client: TestClient, session_id: str) -> None:
    provider = GoalRegistry.register(session_id)
    goal = await provider.create_goal(session_id, "Test Budget Goal")

    first = _top_up(client, session_id, goal.goal_id, 5000)
    assert first.status_code == 200
    assert first.json()["status"] == "success"
    assert first.json()["goal_id"] == goal.goal_id
    assert first.json()["new_budget"]["max_tokens"] == 5000

    second = _top_up(client, session_id, goal.goal_id, 2000)
    assert second.status_code == 200
    assert second.json()["new_budget"]["max_tokens"] == 7000


async def test_top_up_must_be_positive(client: TestClient, session_id: str) -> None:
    provider = GoalRegistry.register(session_id)
    goal = await provider.create_goal(session_id, "Test Budget Goal")

    assert _top_up(client, session_id, goal.goal_id, -100).status_code == 400
    assert _top_up(client, session_id, goal.goal_id, 0).status_code == 400
    stored = await provider.get_goal(goal.goal_id)
    assert stored is not None
    assert stored.budget is None


async def test_top_up_goes_to_the_named_goal_not_the_sessions_latest(client: TestClient, session_id: str) -> None:
    provider = GoalRegistry.register(session_id)
    shown = await provider.create_goal(session_id, "The goal on the card")
    queued = await provider.create_goal(session_id, "Queued behind it")

    response = _top_up(client, session_id, shown.goal_id, 4000)

    assert response.status_code == 200
    assert response.json()["goal_id"] == shown.goal_id
    untouched = await provider.get_goal(queued.goal_id)
    assert untouched is not None
    assert untouched.budget is None


async def test_budget_limited_goal_takes_tokens_and_stays_budget_limited(client: TestClient, session_id: str) -> None:
    """A top-up only raises the cap; putting the goal back to work is the resume control's job."""
    provider = GoalRegistry.register(session_id)
    goal = await provider.create_goal(session_id, "Test Budget Goal")
    await provider.update_status(goal.goal_id, GoalStatus.BUDGET_LIMITED)

    response = _top_up(client, session_id, goal.goal_id, 3000)

    assert response.status_code == 200
    stored = await provider.get_goal(goal.goal_id)
    assert stored is not None
    assert stored.status is GoalStatus.BUDGET_LIMITED


@pytest.mark.parametrize("status", [GoalStatus.COMPLETE, GoalStatus.CANCELLED])
async def test_finished_goal_is_a_state_conflict_and_keeps_its_budget(
    client: TestClient, session_id: str, status: GoalStatus
) -> None:
    provider = GoalRegistry.register(session_id)
    goal = await provider.create_goal(session_id, "Test Budget Goal")
    await provider.update_status(goal.goal_id, status)

    response = _top_up(client, session_id, goal.goal_id, 1000)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "goal_state_conflict"
    stored = await provider.get_goal(goal.goal_id)
    assert stored is not None
    assert stored.budget is None


async def test_unknown_foreign_and_unsafe_goal_ids_are_not_found(client: TestClient, session_id: str) -> None:
    provider = GoalRegistry.register(session_id)
    await provider.create_goal(session_id, "Test Budget Goal")
    other_session = f"{session_id}_other"
    foreign = await GoalRegistry.register(other_session).create_goal(other_session, "Someone else's goal")

    for goal_id in (str(uuid.uuid4()), foreign.goal_id, "../escape", ""):
        assert _top_up(client, session_id, goal_id, 1000).status_code == 404

    untouched = await GoalRegistry.register(other_session).get_goal(foreign.goal_id)
    assert untouched is not None
    assert untouched.budget is None


async def test_top_up_without_a_goal_id_is_rejected(client: TestClient, session_id: str) -> None:
    provider = GoalRegistry.register(session_id)
    await provider.create_goal(session_id, "Test Budget Goal")

    response = client.post(f"/api/v1/goals/{session_id}/budget", json={"additional_tokens": 1000})

    assert response.status_code == 422
