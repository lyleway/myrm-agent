"""How the General Agent service stream carries a turn from the agent to the client, and how it ends the turn.

The stream hands the agent the fields of the request and sends what the agent says through the gateway, which is told
whether a goal is running. It stops forwarding at a cancelled turn, tells the browser session that a turn failed,
announces the recording of a session once the turn is over, and settles the agent's session in whichever way the turn
ends. An approval that cannot be filed, an event whose mascot status cannot be worked out, or an event that is an
object rather than a dict, still reaches the client.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator, AsyncIterator, Sequence
from dataclasses import dataclass, field
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.toolkits.web_search import SearchServiceConfig
from myrm_agent_harness.utils.runtime.cancellation import CancellationToken

from app.ai_agents import GeneralAgentParams
from app.core.types import ModelConfig
from app.services.agent.streaming import ai_agent_service_stream
from app.services.mascot import MascotStateMapper

_CHAT = "chat-turn-lifecycle"
_MESSAGE = "msg-turn-lifecycle"
_ACTION: dict[str, object] = {"action_type": "shell_execute", "reason": "run it"}


def _params(**overrides: object) -> GeneralAgentParams:
    fields: dict[str, object] = {
        "query": "hello",
        "model_cfg": ModelConfig(model="gpt-4o-mini", api_key="test-key"),
        "search_service_cfg": SearchServiceConfig(search_service="tavily"),
        "chat_id": _CHAT,
        "message_id": _MESSAGE,
    }
    return GeneralAgentParams(**{**fields, **overrides})


class _BareEvent:
    """An event that is an object rather than a dict: it supports neither item assignment nor a copy."""

    def __init__(self, event_type: str, data: dict[str, object]) -> None:
        self.type = event_type
        self.data = data


class _CopyableEvent(_BareEvent):
    def __init__(self, event_type: str, data: dict[str, object], *, copy_as: str) -> None:
        super().__init__(event_type, data)
        setattr(self, copy_as, lambda: {"type": self.type, "data": dict(self.data)})


def _agent(
    *,
    events: Sequence[object] = (),
    browser_session: MagicMock | None = None,
    recording_info: dict[str, object] | None = None,
) -> tuple[MagicMock, list[dict[str, object]]]:
    """An agent that answers ``events``, and the keyword arguments each ``process_stream`` call received."""
    calls: list[dict[str, object]] = []

    async def process_stream(**kwargs: object) -> AsyncGenerator[object, None]:
        calls.append(kwargs)
        for event in events:
            yield event

    agent = MagicMock()
    agent.process_stream = process_stream
    agent._browser_session = browser_session
    agent._session_recording_info = recording_info
    return agent, calls


@dataclass
class _Served:
    events: list[object] = field(default_factory=list)
    gateway_kwargs: dict[str, object] = field(default_factory=dict)
    finalize: AsyncMock = field(default_factory=AsyncMock)
    error: Exception | None = None


async def _serve(
    gateway_events: Sequence[object] = (),
    *,
    agent: MagicMock | None = None,
    params: GeneralAgentParams | None = None,
    cancel_token: CancellationToken | None = None,
    extra_context: dict[str, object] | None = None,
    fail_with: Exception | None = None,
    reads_the_agent: bool = False,
    approval_error: Exception | None = None,
) -> _Served:
    """Run the service stream over a stand-in gateway; ``reads_the_agent`` makes the gateway forward the agent's own stream."""
    served = _Served()

    async def execute_stream(raw_stream: AsyncIterator[dict[str, object]], **kwargs: object) -> AsyncIterator[object]:
        served.gateway_kwargs.update(kwargs)
        if reads_the_agent:
            async for event in raw_stream:
                yield event
        for event in gateway_events:
            yield event
        if fail_with is not None:
            raise fail_with

    with (
        patch("app.services.budget.enforcer.should_block_execution", new_callable=AsyncMock, return_value=False),
        patch("app.services.budget.enforcer.reset_session_budget"),
        patch("app.services.agent.streaming.get_agent_gateway", return_value=MagicMock(execute_stream=execute_stream)),
        patch("app.services.agent.streaming.AgentFactory.create_general_agent", return_value=agent or _agent()[0]),
        patch("app.services.agent.execution_cache.finalize_agent_session", served.finalize),
        patch(
            "app.services.approvals.registry.ApprovalRegistry.create_approval",
            new_callable=AsyncMock,
            return_value=MagicMock(id="approval-1"),
            side_effect=approval_error,
        ),
    ):
        try:
            async for chunk in ai_agent_service_stream(
                params or _params(), cancel_token=cancel_token, extra_context=extra_context
            ):
                served.events.append(chunk)
        except Exception as exc:
            served.error = exc
    return served


@pytest.mark.asyncio
async def test_the_agent_is_handed_the_fields_of_the_request_and_what_it_says_reaches_the_client() -> None:
    bare = _BareEvent("message", {"text": "not a dict"})
    agent, calls = _agent(events=[{"type": "message", "data": "hi"}, bare])
    context: dict[str, object] = {"user_id": "u-1"}
    token = CancellationToken()
    params = _params(timezone="Asia/Shanghai", force_external_agent="codex", external_history=True)

    served = await _serve(agent=agent, params=params, cancel_token=token, extra_context=context, reads_the_agent=True)

    assert served.error is None
    (call,) = calls
    assert {key: call[key] for key in ("chat_id", "message_id", "timezone", "force_external_agent", "external_history")} == {
        "chat_id": _CHAT,
        "message_id": _MESSAGE,
        "timezone": "Asia/Shanghai",
        "force_external_agent": "codex",
        "external_history": True,
    }
    assert call["context"] is context
    assert call["cancel_token"] is token
    spoken = [event for event in served.events if isinstance(event, dict) and event.get("type") == "message"]
    assert [event["data"] for event in spoken] == ["hi"]
    wrapped = [event for event in served.events if isinstance(event, dict) and "payload" in event]
    assert [event["payload"] for event in wrapped] == [bare], "an event that is no dict travels as the payload of one"


@pytest.mark.asyncio
@pytest.mark.parametrize("goal", [SimpleNamespace(objective="ship it"), None], ids=["goal-active", "no-goal"])
async def test_the_gateway_is_told_whether_a_goal_is_active_in_the_chat(goal: SimpleNamespace | None) -> None:
    provider = MagicMock()
    provider.get_active_goal = AsyncMock(return_value=goal)

    served = await _serve(extra_context={"goal_provider": provider})

    provider.get_active_goal.assert_awaited_once_with(_CHAT)
    assert served.gateway_kwargs["goal_active"] is (goal is not None)


@pytest.mark.asyncio
async def test_without_a_goal_provider_the_gateway_is_told_no_goal_is_active() -> None:
    served = await _serve()

    assert served.gateway_kwargs["goal_active"] is False


@pytest.mark.asyncio
async def test_a_cancelled_turn_forwards_nothing_and_still_settles_the_agent_session() -> None:
    token = CancellationToken()
    token.cancel()
    agent, _ = _agent()

    served = await _serve([{"type": "message", "data": "late"}], agent=agent, cancel_token=token)

    assert served.error is None
    assert [event for event in served.events if isinstance(event, dict) and event.get("type") == "message"] == []
    served.finalize.assert_awaited_once()
    assert served.finalize.await_args.args == (agent,)
    assert served.finalize.await_args.kwargs["chat_id"] == _CHAT


@pytest.mark.asyncio
async def test_a_turn_that_fails_tells_the_browser_session_and_the_error_reaches_the_caller() -> None:
    browser_session = MagicMock()
    agent, _ = _agent(browser_session=browser_session)

    served = await _serve(agent=agent, fail_with=RuntimeError("gateway exploded"))

    assert isinstance(served.error, RuntimeError)
    assert str(served.error) == "gateway exploded"
    browser_session.mark_task_failure.assert_called_once_with()
    served.finalize.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_turn_that_fails_without_a_browser_session_still_reaches_the_caller() -> None:
    agent, _ = _agent(browser_session=None)

    served = await _serve(agent=agent, fail_with=RuntimeError("gateway exploded"))

    assert str(served.error) == "gateway exploded"
    served.finalize.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("recorded", [True, False])
async def test_a_recorded_session_is_announced_once_the_turn_is_over(recorded: bool) -> None:
    info: dict[str, object] = {"path": "/recordings/session-1.webm"}
    agent, _ = _agent(recording_info=info if recorded else None)

    served = await _serve([{"type": "message", "data": "done"}], agent=agent)

    announcements = [event for event in served.events if isinstance(event, dict) and event.get("type") == "session_recording"]
    assert announcements == ([{"type": "session_recording", "data": info}] if recorded else [])
    if recorded:
        assert served.events[-1] == announcements[0], "the announcement closes the stream"


@pytest.mark.asyncio
async def test_an_approval_that_cannot_be_filed_still_reaches_the_client(caplog: pytest.LogCaptureFixture) -> None:
    request = {"type": "approval_required", "data": dict(_ACTION)}

    with caplog.at_level(logging.ERROR, logger="app.services.agent.streaming"):
        served = await _serve([request], approval_error=RuntimeError("approval store down"))

    (delivered,) = [event for event in served.events if isinstance(event, dict) and event.get("type") == "approval_required"]
    assert isinstance(delivered["data"], dict)
    assert "approval_id" not in delivered["data"]
    assert "Failed to persist approval: approval store down" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("copy_as", ["to_dict", "model_dump"])
async def test_an_event_object_that_can_be_copied_reaches_the_client_as_a_dict_with_its_mascot_status(copy_as: str) -> None:
    event = _CopyableEvent("tool_error", {"message": "boom"}, copy_as=copy_as)

    served = await _serve([event])

    (delivered,) = [chunk for chunk in served.events if isinstance(chunk, dict) and chunk.get("type") == "tool_error"]
    assert delivered["data"] == {"message": "boom"}
    assert delivered["mascot_status"] == MascotStateMapper.map_event_to_mascot_state("tool_error", {"message": "boom"}).value


@pytest.mark.asyncio
async def test_an_event_object_that_cannot_be_copied_reaches_the_client_untouched() -> None:
    event = _BareEvent("message", {"text": "plain"})

    served = await _serve([event])

    assert served.error is None
    assert served.events[-1] is event


@pytest.mark.asyncio
async def test_an_event_whose_mascot_status_cannot_be_worked_out_still_reaches_the_client(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (
        patch.object(MascotStateMapper, "map_event_to_mascot_state", side_effect=RuntimeError("mapper broke")),
        caplog.at_level(logging.WARNING, logger="app.services.agent.streaming"),
    ):
        served = await _serve([{"type": "message", "data": "hello"}])

    (delivered,) = [chunk for chunk in served.events if isinstance(chunk, dict) and chunk.get("type") == "message"]
    assert delivered["data"] == "hello"
    assert "mascot_status" not in delivered
    assert "Failed to inject mascot status to event: mapper broke" in caplog.text
