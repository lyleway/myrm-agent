"""Goal budget handling in stream_loop: the live circuit breaker mid-stream and the goal card on ``message_end``.

The breaker ends a turn the moment its estimated token spend reaches the goal's budget, without waiting for the
provider's usage report; ``message_end`` carries the goal's latest state so the UI card needs no second request.
"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from myrm_agent_harness.agent.goals.types import GoalStatus
from myrm_agent_harness.utils.runtime.cancellation import CancelReason

from app.services.agent.goals.goal_registry import GoalRegistry
from app.services.agent.stream_session.stream_notices import BUDGET_EXHAUSTED_NOTICE
from app.services.infra.system_notification import SystemNotificationService
from tests.support.stream_loop_session import (
    CHAT_ID,
    Event,
    as_dict,
    drive,
    lane_votes,
    make_session,
    of_type,
    scripted_stream,
)

_REPLY_TEXT = "x" * 30  # more than the 20 estimated tokens that make the loop check the goal
_BUDGET = {"max_tokens": 1000, "max_usd": 5.0, "max_time_seconds": 600, "max_turns": 20}


@pytest.fixture(autouse=True)
def _plain_lane() -> Iterator[None]:
    with lane_votes():
        yield


def _goal(*, status: GoalStatus = GoalStatus.ACTIVE, tokens_used: int = 0, has_budget: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        goal_id="goal-1",
        objective="ship the report",
        ui_summary="Shipping the report",
        status=status,
        tokens_used=tokens_used,
        time_used_seconds=12,
        turns_used=3,
        constraints=["no deploys"],
        acceptance_criteria=["tests pass"],
        metadata={"pause_reason": "budget", "deliverables": ["report.md"]},
        budget=SimpleNamespace(**_BUDGET) if has_budget else None,
    )


def _live_provider(goal: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(get_active_goal=AsyncMock(return_value=goal), update_status=AsyncMock())


def _reply() -> Event:
    return {"type": "message", "data": _REPLY_TEXT}


def _message_end() -> Event:
    return {"type": "message_end", "usage": {}}


@pytest.mark.asyncio
@pytest.mark.parametrize("locale", ["en", "zh-CN"])
async def test_a_turn_that_reaches_its_budget_is_cancelled_and_announced(locale: str) -> None:
    provider = _live_provider(_goal(tokens_used=990))
    session = make_session(goal_provider=provider, locale=locale)

    with patch.object(SystemNotificationService, "create_notification", new_callable=AsyncMock) as notify:
        events = await drive(session, scripted_stream([_reply(), _reply()]))

    provider.update_status.assert_awaited_once_with("goal-1", GoalStatus.BUDGET_LIMITED)
    session.cancel_token.cancel.assert_called_once_with(CancelReason.USER_CANCELLED)
    card = as_dict(of_type(events, "goal_status")[0]["data"])
    assert card["status"] == "budget_limited"
    assert card["tokens_used"] == 990 + len(_REPLY_TEXT)
    assert card["budget"] == _BUDGET
    notice = BUDGET_EXHAUSTED_NOTICE["zh" if locale == "zh-CN" else "en"]
    assert [event["data"] for event in of_type(events, "message")] == [notice]
    session.collector.feed_sse.assert_any_call(notice)
    notify.assert_awaited_once()
    assert notify.await_args is not None
    assert notify.await_args.kwargs["source"] == "goal_budget"
    assert as_dict(notify.await_args.kwargs["meta_data"])["goal_id"] == "goal-1"


@pytest.mark.asyncio
async def test_usage_reported_by_the_provider_trips_the_breaker_too() -> None:
    provider = _live_provider(_goal(tokens_used=100))
    session = make_session(goal_provider=provider)
    usage: Event = {"type": "token_usage", "data": {"usage": {"total_tokens": 2000}}}

    with patch.object(SystemNotificationService, "create_notification", new_callable=AsyncMock):
        events = await drive(session, scripted_stream([usage, _reply()]))

    provider.update_status.assert_awaited_once_with("goal-1", GoalStatus.BUDGET_LIMITED)
    assert as_dict(of_type(events, "goal_status")[0]["data"])["tokens_used"] == 100 + 2000


@pytest.mark.asyncio
async def test_a_failing_budget_notification_does_not_break_the_turn_ending() -> None:
    session = make_session(goal_provider=_live_provider(_goal(tokens_used=990)))

    with patch.object(
        SystemNotificationService, "create_notification", new_callable=AsyncMock, side_effect=RuntimeError("db down")
    ):
        events = await drive(session, scripted_stream([_reply(), _reply()]))

    assert len(of_type(events, "goal_status")) == 1
    assert len(of_type(events, "message")) == 1


@pytest.mark.asyncio
async def test_a_turn_under_its_budget_runs_on_and_reports_the_goal() -> None:
    provider = _live_provider(_goal(tokens_used=10))
    session = make_session(goal_provider=provider)

    events = await drive(session, scripted_stream([_reply()]))

    provider.update_status.assert_not_awaited()
    session.cancel_token.cancel.assert_not_called()
    assert [as_dict(event["data"])["status"] for event in of_type(events, "goal_status")] == ["active"]
    assert [event["data"] for event in of_type(events, "message")] == [_REPLY_TEXT]


@pytest.mark.asyncio
async def test_a_goal_without_a_budget_is_not_watched() -> None:
    provider = _live_provider(_goal(has_budget=False))

    events = await drive(make_session(goal_provider=provider), scripted_stream([_reply()]))

    provider.update_status.assert_not_awaited()
    assert of_type(events, "goal_status") == []


@pytest.mark.asyncio
@pytest.mark.parametrize("has_budget", [True, False])
async def test_message_end_carries_the_latest_goal_state(has_budget: bool) -> None:
    provider = SimpleNamespace(get_latest_goal=AsyncMock(return_value=_goal(tokens_used=300, has_budget=has_budget)))

    with patch.object(GoalRegistry, "get_provider", return_value=provider) as get_provider:
        events = await drive(make_session(), scripted_stream([_message_end()]))

    get_provider.assert_called_once_with(CHAT_ID)
    provider.get_latest_goal.assert_awaited_once_with(CHAT_ID)
    card = as_dict(of_type(events, "message_end")[0]["goal_status"])
    assert card["goal_id"] == "goal-1"
    assert card["status"] == "active"
    assert card["tokens_used"] == 300
    assert card["reason"] == "budget"
    assert card["deliverables"] == ["report.md"]
    assert card["budget"] == (_BUDGET if has_budget else None)
    assert of_type(events, "message") == []


@pytest.mark.asyncio
async def test_message_end_without_a_goal_carries_no_goal_state() -> None:
    provider = SimpleNamespace(get_latest_goal=AsyncMock(return_value=None))

    with patch.object(GoalRegistry, "get_provider", return_value=provider):
        events = await drive(make_session(), scripted_stream([_message_end()]))

    assert "goal_status" not in of_type(events, "message_end")[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("notification_fails", [False, True])
async def test_message_end_of_a_budget_limited_goal_is_preceded_by_the_notice(notification_fails: bool) -> None:
    provider = SimpleNamespace(get_latest_goal=AsyncMock(return_value=_goal(status=GoalStatus.BUDGET_LIMITED, tokens_used=1000)))
    session = make_session()
    notify_failure = RuntimeError("db down") if notification_fails else None

    with (
        patch.object(GoalRegistry, "get_provider", return_value=provider),
        patch.object(
            SystemNotificationService, "create_notification", new_callable=AsyncMock, side_effect=notify_failure
        ) as notify,
    ):
        events = await drive(session, scripted_stream([_message_end()]))

    assert [event["type"] for event in events if event["type"] in {"message", "message_end"}] == ["message", "message_end"]
    notice = BUDGET_EXHAUSTED_NOTICE["en"]
    assert of_type(events, "message")[0]["data"] == notice
    session.collector.feed_sse.assert_any_call(notice)
    notify.assert_awaited_once()
    assert notify.await_args is not None
    assert as_dict(notify.await_args.kwargs["meta_data"])["action_url"] == f"/{CHAT_ID}"
