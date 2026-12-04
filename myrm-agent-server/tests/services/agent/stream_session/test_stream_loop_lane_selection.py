"""Which lane stream_loop gives a turn once the heuristics have voted: workflow escalation, wiki lane, workflow suggestion."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from unittest.mock import patch

import pytest

from app.services.agent.stream_session import stream_loop
from tests.support.stream_loop_session import (
    MESSAGE_ID,
    Event,
    ScriptedStream,
    drive,
    lane_votes,
    make_session,
    of_type,
    scripted_stream,
)

_DW_FACTORY = "app.services.agent.stream_session.stream_lane_factory.create_dynamic_workflow_stream"


def _agent_reply() -> Event:
    return {"type": "message", "data": "agent reply"}


def _no_agent_lane() -> ScriptedStream:
    """An agent stream that fails the test if the turn is ever routed to it."""
    return scripted_stream([], then_raise=AssertionError("the agent lane must not run"))


def _lane_reply(text: str) -> Callable[..., AsyncIterator[Event]]:
    """A stand-in for a lane factory (their own signatures differ) that answers with ``text``."""

    async def _stream(*_args: object, **_kwargs: object) -> AsyncIterator[Event]:
        yield {"type": "message", "data": text}
        yield {"type": "message_end", "usage": {}}

    return _stream


def _replies(events: list[Event]) -> list[object]:
    return [event["data"] for event in of_type(events, "message")]


@pytest.mark.asyncio
async def test_auto_escalation_hands_the_turn_to_the_dynamic_workflow() -> None:
    with lane_votes(escalate=True), patch(_DW_FACTORY, side_effect=_lane_reply("from dw")) as dw:
        events = await drive(make_session(), _no_agent_lane())

    dw.assert_called_once()
    assert dw.call_args.kwargs["workflow_template_id"] is None
    assert _replies(events) == ["from dw"]


@pytest.mark.asyncio
async def test_a_resumed_turn_is_never_auto_escalated() -> None:
    with lane_votes(escalate=True), patch(_DW_FACTORY) as dw:
        events = await drive(make_session(resume_value="approved"), scripted_stream([_agent_reply()]))

    dw.assert_not_called()
    assert _replies(events) == ["agent reply"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("security_config", "unattended"),
    [
        ({"yolo_mode_enabled": True, "plan_confirm_enabled": True}, True),
        ({"yoloModeEnabled": True, "planConfirmEnabled": True}, True),
        ({"plan_confirm_enabled": False}, True),
        ({"yolo_mode_enabled": False, "plan_confirm_enabled": True}, False),
        ({"yoloModeEnabled": False, "planConfirmEnabled": True}, False),
        (None, False),
    ],
    ids=["yolo", "yolo-camel-case", "plan-confirm-off", "plan-confirm-on", "plan-confirm-on-camel-case", "no-security-config"],
)
async def test_the_workflow_plan_is_auto_approved_only_when_the_security_config_allows_it(
    security_config: dict[str, bool] | None, unattended: bool
) -> None:
    session = make_session()
    session.params.security_config_raw = security_config

    with lane_votes(escalate=True), patch(_DW_FACTORY, side_effect=_lane_reply("from dw")) as dw:
        await drive(session, _no_agent_lane())

    assert dw.call_args.kwargs["unattended"] is unattended


@pytest.mark.asyncio
async def test_the_wiki_lane_answers_a_turn_the_heuristic_routes_to_it() -> None:
    session = make_session()

    with (
        lane_votes(wiki=True),
        patch.object(stream_loop, "create_wiki_knowledge_lane_stream", side_effect=_lane_reply("from wiki")) as wiki,
    ):
        events = await drive(session, _no_agent_lane())

    wiki.assert_called_once_with(session.params, session.cancel_token)
    assert _replies(events) == ["from wiki"]


@pytest.mark.asyncio
async def test_a_turn_worth_a_workflow_gets_the_suggestion_before_the_agent_reply() -> None:
    with lane_votes(suggest=True):
        events = await drive(make_session(), scripted_stream([_agent_reply()]))

    suggestion = next(event for event in events if event.get("step_key") == "workflow_suggestion")
    assert suggestion["messageId"] == MESSAGE_ID
    assert suggestion["data"] == {"phase": "workflow_suggestion", "status": "suggested", "routing_tier": "complex"}
    assert events.index(suggestion) < events.index(of_type(events, "message")[0])


@pytest.mark.asyncio
async def test_a_resumed_turn_gets_no_workflow_suggestion() -> None:
    with lane_votes(suggest=True):
        events = await drive(make_session(resume_value="approved"), scripted_stream([_agent_reply()]))

    assert [event for event in events if event.get("step_key") == "workflow_suggestion"] == []
