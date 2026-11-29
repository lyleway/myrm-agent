"""run_agent_stream hands a reserved turn and a buffer of its own to the E1 launcher, always releases its reservation, refuses a resume the approval timeout already answered, binds a resume to the agent of the turn that asked, and retires the card a new message leaves unanswered."""

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.responses import JSONResponse
from myrm_agent_harness.agent.middlewares.approval.scheduler import ApprovalTimeoutScheduler
from myrm_agent_harness.agent.streaming.stream_buffer import GlobalStreamRegistry

from app.services.agent.stream_session import run_agent_stream
from app.services.agent.streaming_support.stream_collector import ACTIVE_COLLECTORS, StreamContentCollector

_ORCHESTRATOR = "app.services.agent.stream_session.orchestrator"


@pytest.fixture(autouse=True)
def _fresh_timeout_arbiter() -> Iterator[None]:
    ApprovalTimeoutScheduler.get().cancel_all()
    yield
    ApprovalTimeoutScheduler.get().cancel_all()


@pytest.fixture
def handoff(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Run every pre-reserve step as a no-op so run_agent_stream reaches the launcher."""
    request = MagicMock()
    request.action_mode = "general"
    request.resume_value = None
    request.chat_id = "chat-handoff"
    request.message_id = "msg-handoff"
    request.query = "hello"

    http_request = MagicMock()

    async def _stream() -> AsyncIterator[bytes]:
        yield b""

    http_request.stream = _stream

    for step in ("try_stream_reconnect", "check_stream_risk", "prevalidate_archive_restore_actions"):
        monkeypatch.setattr(f"{_ORCHESTRATOR}.{step}", AsyncMock(return_value=None))
    bind_agent = AsyncMock(return_value=None)
    monkeypatch.setattr(f"{_ORCHESTRATOR}.bind_resumed_agent", bind_agent)
    monkeypatch.setattr(f"{_ORCHESTRATOR}._count_pending_approvals", AsyncMock(return_value=0))
    monkeypatch.setattr(
        "app.services.agent.context_guard_service.ContextGuardService.guard_inbound_prompt",
        AsyncMock(return_value=SimpleNamespace(is_spilled=False)),
    )

    reservation = MagicMock()
    reservation.try_reserve = MagicMock(return_value=None)
    monkeypatch.setattr(f"{_ORCHESTRATOR}.ChatSessionReservation", lambda: reservation)

    buffer = MagicMock()
    registry = MagicMock()
    registry.start_run = AsyncMock(return_value=buffer)
    registry.get_or_create = AsyncMock(return_value=MagicMock(name="reattached_buffer"))
    monkeypatch.setattr(GlobalStreamRegistry, "get", staticmethod(lambda: registry))

    launcher = AsyncMock(return_value=JSONResponse(content={"status": "accepted"}))
    monkeypatch.setattr(
        "app.services.agent.stream_session.orchestrator_turn_launch.launch_early_buffered_stream",
        launcher,
    )
    return SimpleNamespace(
        request=request,
        http_request=http_request,
        reservation=reservation,
        buffer=buffer,
        registry=registry,
        launcher=launcher,
        bind_agent=bind_agent,
    )


@pytest.mark.asyncio
async def test_reserved_turn_is_handed_to_the_launcher(handoff: SimpleNamespace) -> None:
    response = await run_agent_stream(handoff.request, handoff.http_request)

    assert response is handoff.launcher.return_value
    handoff.launcher.assert_awaited_once()
    kwargs = handoff.launcher.await_args.kwargs
    assert kwargs["request"] is handoff.request
    assert kwargs["buffer"] is handoff.buffer
    assert kwargs["registry"] is handoff.registry
    assert kwargs["session_reservation"] is handoff.reservation
    assert kwargs["text_content"] == "hello"
    handoff.reservation.release.assert_called_once_with()


@pytest.mark.asyncio
@pytest.mark.parametrize("resume_value", [None, {"decision": "approve"}], ids=["new turn", "approval resume"])
async def test_every_launched_run_gets_a_buffer_of_its_own(handoff: SimpleNamespace, resume_value: dict[str, str] | None) -> None:
    """A resume reuses the message id of the turn that asked for the approval; that turn's finished buffer would replay it."""
    handoff.request.resume_value = resume_value

    await run_agent_stream(handoff.request, handoff.http_request)

    handoff.registry.start_run.assert_awaited_once_with("msg-handoff")
    handoff.registry.get_or_create.assert_not_awaited()
    assert handoff.launcher.await_args.kwargs["buffer"] is handoff.buffer


@pytest.mark.asyncio
async def test_reservation_is_released_when_the_launcher_fails(handoff: SimpleNamespace) -> None:
    handoff.launcher.side_effect = RuntimeError("launch failed")

    with pytest.raises(RuntimeError, match="launch failed"):
        await run_agent_stream(handoff.request, handoff.http_request)

    handoff.reservation.release.assert_called_once_with()


@pytest.mark.asyncio
async def test_resume_already_resolved_by_someone_else_is_refused_with_409(handoff: SimpleNamespace) -> None:
    handoff.request.resume_value = {"decision": "approve"}
    ApprovalTimeoutScheduler.get().resolve_if_first("chat-handoff")  # the timer or another client resolved it first

    response = await run_agent_stream(handoff.request, handoff.http_request)

    assert isinstance(response, JSONResponse)
    assert response.status_code == 409
    assert json.loads(bytes(response.body)) == {"detail": "This approval has already been resolved."}
    handoff.launcher.assert_not_awaited()
    handoff.registry.start_run.assert_not_awaited()
    handoff.reservation.release.assert_called_once_with()


@pytest.mark.asyncio
async def test_only_the_first_resume_reaches_the_launcher(handoff: SimpleNamespace) -> None:
    handoff.request.resume_value = {"decision": "approve"}

    first = await run_agent_stream(handoff.request, handoff.http_request)
    second = await run_agent_stream(handoff.request, handoff.http_request)

    assert first is handoff.launcher.return_value
    assert isinstance(second, JSONResponse)
    assert second.status_code == 409
    handoff.launcher.assert_awaited_once()


@pytest.mark.asyncio
async def test_refused_resume_is_recorded_as_a_failed_turn(
    handoff: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = AsyncMock()
    monkeypatch.setattr(f"{_ORCHESTRATOR}.has_turn_capability_terminal_context", lambda _request: True)
    monkeypatch.setattr(f"{_ORCHESTRATOR}.record_turn_capability_send_failed", record)
    handoff.request.resume_value = {"decision": "approve"}
    ApprovalTimeoutScheduler.get().resolve_if_first("chat-handoff")

    await run_agent_stream(handoff.request, handoff.http_request)

    record.assert_awaited_once_with(handoff.request, "unknown_error")


@pytest.mark.asyncio
async def test_a_new_run_leaves_the_timeout_arbiter_untouched(handoff: SimpleNamespace) -> None:
    await run_agent_stream(handoff.request, handoff.http_request)

    assert ApprovalTimeoutScheduler.get().resolve_if_first("chat-handoff") is True


@pytest.mark.asyncio
async def test_a_resume_is_bound_to_its_agent_before_it_reaches_the_launcher(handoff: SimpleNamespace) -> None:
    """The launcher and everything after it read the agent from the request, so the bind comes first."""
    handoff.request.resume_value = {"decision": "approve"}
    handoff.request.agent_id = None

    async def _bind(request: MagicMock) -> None:
        request.agent_id = "agent-7"

    seen: list[str | None] = []

    async def _launch(**kwargs: MagicMock) -> JSONResponse:
        seen.append(kwargs["request"].agent_id)
        return JSONResponse(content={"status": "accepted"})

    handoff.bind_agent.side_effect = _bind
    handoff.launcher.side_effect = _launch

    await run_agent_stream(handoff.request, handoff.http_request)

    handoff.bind_agent.assert_awaited_once_with(handoff.request)
    assert seen == ["agent-7"]


@pytest.mark.asyncio
async def test_a_new_turn_is_not_bound_to_an_agent(handoff: SimpleNamespace) -> None:
    await run_agent_stream(handoff.request, handoff.http_request)

    handoff.bind_agent.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_resume_whose_agent_cannot_be_read_leaves_the_approval_answerable(handoff: SimpleNamespace) -> None:
    """The bind runs before the approval is taken from the timer: a failed read must not leave a card nobody can answer."""
    handoff.request.resume_value = {"decision": "approve"}
    handoff.bind_agent.side_effect = RuntimeError("database is locked")

    with pytest.raises(RuntimeError, match="database is locked"):
        await run_agent_stream(handoff.request, handoff.http_request)

    handoff.launcher.assert_not_awaited()
    handoff.reservation.try_reserve.assert_not_called()
    assert ApprovalTimeoutScheduler.get().resolve_if_first("chat-handoff") is True


def _parked_behind_a_tool_approval(chat_id: str) -> StreamContentCollector:
    collector = StreamContentCollector(chat_id=chat_id)
    collector.feed_event({"type": "tool_approval_request", "messageId": "msg-handoff", "data": {"actionRequests": []}})
    assert collector.has_pending_tool_approval() is True
    return collector


@pytest.mark.asyncio
async def test_an_accepted_resume_stops_the_parked_run_from_offering_the_answered_card(handoff: SimpleNamespace) -> None:
    """Until the resumed run registers its own collector the parked one is still the chat's: a reloading page must not get the card."""
    parked = _parked_behind_a_tool_approval("chat-handoff")
    handoff.request.resume_value = {"decision": "approve"}
    try:
        await run_agent_stream(handoff.request, handoff.http_request)

        assert parked.has_pending_tool_approval() is False
        assert ACTIVE_COLLECTORS.get("chat-handoff") is parked
    finally:
        parked.cleanup()


@pytest.mark.asyncio
async def test_a_refused_resume_leaves_the_parked_run_as_it_was(handoff: SimpleNamespace) -> None:
    parked = _parked_behind_a_tool_approval("chat-handoff")
    handoff.request.resume_value = {"decision": "approve"}
    ApprovalTimeoutScheduler.get().resolve_if_first("chat-handoff")
    try:
        await run_agent_stream(handoff.request, handoff.http_request)

        assert parked.has_pending_tool_approval() is True
    finally:
        parked.cleanup()


def _parked_behind_a_clarification(chat_id: str) -> StreamContentCollector:
    collector = StreamContentCollector(chat_id=chat_id)
    collector.feed_event({"type": "clarification_required", "messageId": "msg-handoff", "data": {}})
    assert collector.has_pending_hitl_replay() is True
    return collector


@pytest.mark.asyncio
async def test_a_new_message_retires_the_card_a_parked_run_holds(handoff: SimpleNamespace) -> None:
    """The user moved on instead of answering: the card's timer must not resume the old conversation, and a late answer is refused."""
    fired = AsyncMock()
    ApprovalTimeoutScheduler.get().schedule("chat-handoff", 0.05, "deny", fired)
    parked = _parked_behind_a_clarification("chat-handoff")
    try:
        await run_agent_stream(handoff.request, handoff.http_request)
        await asyncio.sleep(0.2)

        fired.assert_not_awaited()
        assert ACTIVE_COLLECTORS.get("chat-handoff") is None
        assert ApprovalTimeoutScheduler.get().resolve_if_first("chat-handoff") is False
    finally:
        parked.cleanup()


@pytest.mark.asyncio
async def test_a_message_the_busy_chat_refuses_leaves_the_card_as_it_was(handoff: SimpleNamespace) -> None:
    """A refused message changed nothing in the conversation: the card stays answerable."""
    handoff.reservation.try_reserve.return_value = MagicMock(name="busy")
    parked = _parked_behind_a_clarification("chat-handoff")
    try:
        await run_agent_stream(handoff.request, handoff.http_request)

        assert ACTIVE_COLLECTORS.get("chat-handoff") is parked
        assert ApprovalTimeoutScheduler.get().resolve_if_first("chat-handoff") is True
    finally:
        parked.cleanup()


@pytest.mark.asyncio
async def test_an_answer_does_not_retire_the_card_it_answers(handoff: SimpleNamespace) -> None:
    """The resumed run takes the chat over from the parked run; retiring the card here would refuse the answer that carries it."""
    handoff.request.resume_value = {"card-1": {"answer": "yes"}}
    parked = _parked_behind_a_clarification("chat-handoff")
    try:
        response = await run_agent_stream(handoff.request, handoff.http_request)

        assert response is handoff.launcher.return_value
        assert ACTIVE_COLLECTORS.get("chat-handoff") is parked
        assert parked.has_pending_hitl_replay() is True
    finally:
        parked.cleanup()
