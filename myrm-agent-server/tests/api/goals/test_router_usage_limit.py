"""Goals that wait for a provider usage limit: status payload, "retry now" and pause."""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.services.agent.goals.goal_registry import GoalRegistry
from app.services.agent.goals.usage_limit_resume import ResumeResult
from tests.api.goals.conftest import ControlCall


@pytest.mark.asyncio
async def test_status_exposes_the_usage_limit_hold_for_the_goal_panel(client: TestClient):
    """The Goal panel renders the resume time from ``metadata.wait_kind`` / ``wait_resume_at``."""
    session_id = f"test_session_usage_limit_status_{uuid.uuid4().hex}"
    resume_at = datetime.now(UTC) + timedelta(hours=2)
    provider = GoalRegistry.register(session_id)
    goal = await provider.create_goal(session_id, "Long job")
    await provider.enter_wait(goal.goal_id, reason="limit", kind="usage_limit", resume_at=resume_at)

    response = client.get(f"/api/v1/goals/{session_id}/status")

    assert response.status_code == 200
    data = response.json()["goal"]
    assert data["status"] == "wait"
    assert data["metadata"]["wait_kind"] == "usage_limit"
    assert data["metadata"]["wait_resume_at"] == resume_at.isoformat()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outcome", "expected_status", "expected_code"),
    [("RESUMED", 200, None), ("BUSY", 409, "goal_busy"), ("NOT_WAITING", 409, "goal_state_conflict")],
)
async def test_unwait_on_usage_limit_wait_resumes_through_the_wake_path(
    control: ControlCall, outcome: str, expected_status: int, expected_code: str | None
):
    """'Retry now' on a usage-limit wait must start the turn of the named goal, not just flip the status."""
    session_id = f"test_session_usage_limit_{uuid.uuid4().hex}"
    provider = GoalRegistry.register(session_id)
    goal = await provider.create_goal(session_id, "Long job")
    await provider.enter_wait(goal.goal_id, reason="limit", kind="usage_limit")

    with patch(
        "app.services.agent.goals.usage_limit_resume.resume_goal_after_usage_limit",
        new_callable=AsyncMock,
        return_value=ResumeResult[outcome],
    ) as resume:
        response = control(session_id, goal.goal_id, "unwait")

    resume.assert_awaited_once_with(session_id, goal.goal_id)
    assert response.status_code == expected_status
    if expected_code is not None:
        assert response.json()["detail"]["code"] == expected_code


@pytest.mark.asyncio
async def test_pause_keeps_a_goal_that_waits_for_a_usage_limit_and_resume_clears_the_hold(
    client: TestClient, control: ControlCall
):
    """Pause stops the automatic wake-up without cancelling; resuming later drops the stale hold."""
    session_id = f"test_session_usage_limit_pause_{uuid.uuid4().hex}"
    provider = GoalRegistry.register(session_id)
    goal = await provider.create_goal(session_id, "Long job")
    await provider.enter_wait(goal.goal_id, reason="limit", kind="usage_limit", resume_at=datetime.now(UTC) + timedelta(hours=2))

    response = control(session_id, goal.goal_id, "pause", note="Need my quota this morning")

    assert response.status_code == 200
    assert response.json()["new_status"] == "paused"
    paused = client.get(f"/api/v1/goals/{session_id}/status").json()["goal"]
    assert paused["status"] == "paused"
    assert paused["reason"] == "Need my quota this morning"

    response = control(session_id, goal.goal_id, "resume")

    assert response.status_code == 200
    assert response.json()["new_status"] == "active"
    resumed = client.get(f"/api/v1/goals/{session_id}/status").json()["goal"]
    assert "wait_kind" not in resumed["metadata"]
    assert "wait_resume_at" not in resumed["metadata"]


@pytest.mark.asyncio
async def test_pausing_a_paused_goal_again_succeeds_without_writing(client: TestClient, control: ControlCall):
    """A repeated pause (a double click, a retry after a lost reply) is a success that keeps the first pause as it was."""
    session_id = f"test_session_pause_twice_{uuid.uuid4().hex}"
    provider = GoalRegistry.register(session_id)
    goal = await provider.create_goal(session_id, "Once")

    assert control(session_id, goal.goal_id, "pause", note="first").status_code == 200
    response = control(session_id, goal.goal_id, "pause", note="second")

    assert response.status_code == 200
    assert response.json()["new_status"] == "paused"
    assert client.get(f"/api/v1/goals/{session_id}/status").json()["goal"]["reason"] == "first"
