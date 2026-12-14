"""Goal cancel and resume over HTTP: cancel reaches every open goal, resume puts the goal back to work."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from myrm_agent_harness.agent.goals.protocols import GoalProvider
from myrm_agent_harness.agent.goals.types import GoalStatus
from myrm_agent_harness.utils.runtime.cancellation import CancellationRegistry, CancellationToken, CancelReason

from app.services.agent.goals import goal_controls
from app.services.agent.goals.goal_registry import GoalRegistry
from tests.api.goals.conftest import ControlCall


@pytest.fixture
def session_id() -> str:
    return f"goal-controls-{uuid.uuid4().hex[:8]}"


@pytest.fixture
def stopping_message_id() -> Iterator[str]:
    """The message id of a running turn that was told to stop."""
    message_id = f"msg-{uuid.uuid4().hex[:8]}"
    token = CancellationToken(request_id=message_id)
    CancellationRegistry.register(token)
    token.cancel(CancelReason.USER_CANCELLED)
    yield message_id
    CancellationRegistry.unregister(message_id)


def _gateway_stub(
    *,
    is_draining: bool = False,
    is_session_active: bool = False,
    message_id: Callable[[str], str | None] = lambda _sid: None,
) -> SimpleNamespace:
    """A gateway reduced to what the goal controls read; its turn is stopping only through the message id's token."""
    return SimpleNamespace(
        is_draining=is_draining,
        is_session_active=lambda _sid: is_session_active,
        get_active_message_id=message_id,
        is_session_interrupted=lambda _sid: False,
    )


async def _goal_in_status(sid: str, status: GoalStatus) -> tuple[GoalProvider, str]:
    provider = GoalRegistry.register(sid)
    goal = await provider.create_goal(sid, "Ship the report")
    if status is not GoalStatus.ACTIVE:
        await provider.update_status(goal.goal_id, status)
    return provider, goal.goal_id


@pytest.mark.parametrize(
    "status",
    [
        GoalStatus.ACTIVE,
        GoalStatus.PAUSED,
        GoalStatus.BUDGET_LIMITED,
        GoalStatus.NEEDS_HUMAN_REVIEW,
        GoalStatus.WAIT,
        GoalStatus.PENDING_APPROVAL,
    ],
)
async def test_cancel_reaches_every_open_goal(control: ControlCall, session_id: str, status: GoalStatus) -> None:
    _, goal_id = await _goal_in_status(session_id, status)

    response = control(session_id, goal_id, "cancel")

    assert response.status_code == 200
    assert response.json() == {"status": "success", "goal_id": goal_id, "new_status": "cancelled"}


async def test_cancel_with_only_a_finished_goal_is_a_state_conflict(control: ControlCall, session_id: str) -> None:
    provider, goal_id = await _goal_in_status(session_id, GoalStatus.COMPLETE)

    response = control(session_id, goal_id, "cancel")

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "goal_state_conflict"
    finished = await provider.get_goal(goal_id)
    assert finished is not None
    assert finished.status is GoalStatus.COMPLETE


@pytest.mark.parametrize("status", [GoalStatus.PAUSED, GoalStatus.BUDGET_LIMITED])
async def test_resume_puts_the_goal_back_to_work(
    control: ControlCall, goal_stream_trigger: AsyncMock, session_id: str, status: GoalStatus
) -> None:
    _, goal_id = await _goal_in_status(session_id, status)

    response = control(session_id, goal_id, "resume")

    assert response.status_code == 200
    assert response.json()["new_status"] == "active"
    goal_stream_trigger.assert_awaited_once()
    assert goal_stream_trigger.await_args is not None
    started_session, started_goal = goal_stream_trigger.await_args.args
    assert started_session == session_id
    assert started_goal.goal_id == goal_id
    assert started_goal.status is GoalStatus.ACTIVE


@pytest.mark.parametrize(
    "gateway",
    [
        _gateway_stub(is_session_active=True),
        _gateway_stub(is_draining=True),
    ],
    ids=["session-busy", "app-draining"],
)
async def test_resume_does_not_start_a_second_turn_when_the_session_cannot_take_one(
    control: ControlCall, goal_stream_trigger: AsyncMock, session_id: str, gateway: SimpleNamespace
) -> None:
    _, goal_id = await _goal_in_status(session_id, GoalStatus.PAUSED)

    with (
        patch("app.services.agent.goals.goal_controls.get_agent_gateway", return_value=gateway),
        patch.object(goal_controls, "_STOP_WAIT_SECONDS", 0.05),
    ):
        response = control(session_id, goal_id, "resume")

    assert response.status_code == 200
    assert response.json()["new_status"] == "active"
    goal_stream_trigger.assert_not_awaited()


async def test_resume_waits_for_the_stopped_turn_before_starting_the_next(
    control: ControlCall, goal_stream_trigger: AsyncMock, session_id: str, stopping_message_id: str
) -> None:
    _, goal_id = await _goal_in_status(session_id, GoalStatus.PAUSED)
    polls = iter([stopping_message_id, stopping_message_id])
    gateway = _gateway_stub(message_id=lambda _sid: next(polls, None))

    with (
        patch("app.services.agent.goals.goal_controls.get_agent_gateway", return_value=gateway),
        patch.object(goal_controls, "_STOP_POLL_SECONDS", 0.001),
    ):
        response = control(session_id, goal_id, "resume")

    assert response.status_code == 200
    assert response.json()["new_status"] == "active"
    goal_stream_trigger.assert_awaited_once()


async def test_resume_is_refused_while_the_stopped_turn_is_still_stopping(
    control: ControlCall, goal_stream_trigger: AsyncMock, session_id: str, stopping_message_id: str
) -> None:
    provider, goal_id = await _goal_in_status(session_id, GoalStatus.PAUSED)
    gateway = _gateway_stub(is_session_active=True, message_id=lambda _sid: stopping_message_id)

    with (
        patch("app.services.agent.goals.goal_controls.get_agent_gateway", return_value=gateway),
        patch.object(goal_controls, "_STOP_POLL_SECONDS", 0.001),
        patch.object(goal_controls, "_STOP_WAIT_SECONDS", 0.05),
    ):
        response = control(session_id, goal_id, "resume")

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "goal_busy"
    goal = await provider.get_goal(goal_id)
    assert goal is not None
    assert goal.status is GoalStatus.PAUSED
    goal_stream_trigger.assert_not_awaited()


async def test_resume_succeeds_even_when_the_turn_could_not_be_started(
    control: ControlCall, goal_stream_trigger: AsyncMock, session_id: str
) -> None:
    _, goal_id = await _goal_in_status(session_id, GoalStatus.PAUSED)
    goal_stream_trigger.return_value = False

    response = control(session_id, goal_id, "resume")

    assert response.status_code == 200
    assert response.json()["new_status"] == "active"
    goal_stream_trigger.assert_awaited_once()


async def test_rejecting_a_review_leaves_the_next_message_to_the_client(
    control: ControlCall, goal_stream_trigger: AsyncMock, session_id: str
) -> None:
    _, goal_id = await _goal_in_status(session_id, GoalStatus.NEEDS_HUMAN_REVIEW)

    response = control(session_id, goal_id, "reject")

    assert response.status_code == 200
    assert response.json()["new_status"] == "active"
    goal_stream_trigger.assert_not_awaited()
