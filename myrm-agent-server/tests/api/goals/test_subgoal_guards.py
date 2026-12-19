"""Subgoal edits are made for the goal and the list a card showed: a changed list, a finished goal or a foreign goal is refused."""

from __future__ import annotations

import uuid
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from myrm_agent_harness.agent.goals.types import Goal, GoalStatus

from app.api.goals import guards
from app.services.agent.goals.goal_registry import GoalRegistry

SubgoalEdit = Callable[[TestClient, str, str], Response]

_EDITS: dict[str, SubgoalEdit] = {
    "add": lambda client, session_id, goal_id: client.post(
        f"/api/v1/goals/{session_id}/subgoals", json={"goal_id": goal_id, "text": "Another step"}
    ),
    "remove": lambda client, session_id, goal_id: client.delete(
        f"/api/v1/goals/{session_id}/subgoals/0", params={"goal_id": goal_id, "created_at": "any"}
    ),
    "clear": lambda client, session_id, goal_id: client.delete(
        f"/api/v1/goals/{session_id}/subgoals", params={"goal_id": goal_id}
    ),
}


@pytest.fixture
def session_id() -> str:
    return f"subgoal-guards-{uuid.uuid4().hex[:8]}"


async def _goal_with_subgoals(session_id: str, texts: list[str], status: GoalStatus = GoalStatus.ACTIVE) -> Goal:
    provider = GoalRegistry.register(session_id)
    goal = await provider.create_goal(session_id, "Ship the report")
    for text in texts:
        await provider.add_subgoal(goal.goal_id, text)
    if status is not goal.status:
        await provider.update_status(goal.goal_id, status)
    stored = await provider.get_goal(goal.goal_id)
    assert stored is not None
    return stored


async def _subgoal_texts(session_id: str, goal: Goal) -> list[str]:
    stored = await GoalRegistry.resolve_provider(session_id).get_goal(goal.goal_id)
    assert stored is not None
    return [subgoal["text"] for subgoal in stored.subgoals]


def _remove(client: TestClient, session_id: str, goal: Goal, index: int, seen: dict[str, str]) -> Response:
    return client.delete(
        f"/api/v1/goals/{session_id}/subgoals/{index}", params={"goal_id": goal.goal_id, "created_at": seen["created_at"]}
    )


async def test_removing_by_a_position_that_moved_removes_nothing(client: TestClient, session_id: str) -> None:
    goal = await _goal_with_subgoals(session_id, ["alpha", "beta", "gamma"])
    alpha, beta, _gamma = goal.subgoals
    assert _remove(client, session_id, goal, 0, alpha).status_code == 200

    stale = _remove(client, session_id, goal, 1, beta)

    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == guards.STATE_CONFLICT_CODE
    assert await _subgoal_texts(session_id, goal) == ["beta", "gamma"]
    assert _remove(client, session_id, goal, 0, beta).status_code == 200
    assert await _subgoal_texts(session_id, goal) == ["gamma"]


@pytest.mark.parametrize("index", [-1, 1, 7])
async def test_removing_a_position_outside_the_list_is_a_conflict(client: TestClient, session_id: str, index: int) -> None:
    goal = await _goal_with_subgoals(session_id, ["alpha"])

    response = _remove(client, session_id, goal, index, goal.subgoals[0])

    assert response.status_code == 409
    assert await _subgoal_texts(session_id, goal) == ["alpha"]


@pytest.mark.parametrize("edit", sorted(_EDITS))
@pytest.mark.parametrize("status", [GoalStatus.COMPLETE, GoalStatus.CANCELLED])
async def test_a_finished_goal_takes_no_subgoal_edits(client: TestClient, session_id: str, edit: str, status: GoalStatus) -> None:
    goal = await _goal_with_subgoals(session_id, ["alpha"], status)

    response = _EDITS[edit](client, session_id, goal.goal_id)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == guards.STATE_CONFLICT_CODE
    assert await _subgoal_texts(session_id, goal) == ["alpha"]


@pytest.mark.parametrize("edit", sorted(_EDITS))
async def test_subgoal_edits_for_a_goal_this_session_does_not_have_are_not_found(
    client: TestClient, session_id: str, edit: str
) -> None:
    foreign = await _goal_with_subgoals(f"{session_id}-other", ["alpha"])
    await _goal_with_subgoals(session_id, [])

    for goal_id in (foreign.goal_id, "goal-of-nobody"):
        response = _EDITS[edit](client, session_id, goal_id)
        assert response.status_code == 404
        assert response.json()["detail"]["code"] == guards.NOT_FOUND_CODE
    assert await _subgoal_texts(f"{session_id}-other", foreign) == ["alpha"]


async def test_a_subgoal_is_added_to_the_goal_the_card_names(client: TestClient, session_id: str) -> None:
    sidelined = await _goal_with_subgoals(session_id, [], GoalStatus.PAUSED)
    running = await _goal_with_subgoals(session_id, [])

    response = _EDITS["add"](client, session_id, sidelined.goal_id)

    assert response.status_code == 200
    assert await _subgoal_texts(session_id, sidelined) == ["Another step"]
    assert await _subgoal_texts(session_id, running) == []
