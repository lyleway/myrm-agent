"""A turn the server starts by itself holds its session and a registered cancel token until it ends, however it ends.

A rewrite of a chat's history holds the session alone: it is no turn, so there is nothing in it to stop.

Checked against the real gateway and cancellation registry. A stop leaves the background jobs of the chat running.
"""

import uuid
from collections.abc import Iterator
from unittest.mock import patch

import pytest
from myrm_agent_harness.utils.runtime.cancellation import CancellationRegistry, CancelReason

from app.services.agent.gateway import AgentBusyError, AgentDrainingError, get_agent_gateway
from app.services.agent.params.workspace_resolve import chat_session_id
from app.services.agent.turn_lease import hold_chat, server_turn_lease
from tests.support.live_background_jobs import live_background_jobs


@pytest.fixture
def chat_id() -> Iterator[str]:
    chat = f"lease-{uuid.uuid4().hex[:8]}"
    yield chat
    # The gateway is one per process: a failing test must not leave its session busy for the next one.
    get_agent_gateway().release_session(chat)


@pytest.mark.asyncio
async def test_the_turn_holds_the_session_and_a_registered_token_while_it_runs(chat_id: str) -> None:
    gateway = get_agent_gateway()

    async with server_turn_lease(chat_id, "turn-1") as token:
        assert gateway.is_session_active(chat_id)
        assert gateway.get_active_message_id(chat_id) == "turn-1"
        assert token.request_id == "turn-1"
        assert not token.is_cancelled

        # A stop finds the turn by its id, and the token the stream runs under is the one it flips.
        assert CancellationRegistry.cancel("turn-1", CancelReason.USER_CANCELLED)
        assert token.is_cancelled


@pytest.mark.asyncio
async def test_the_turn_gives_back_its_session_and_token_when_it_ends(chat_id: str) -> None:
    async with server_turn_lease(chat_id, "turn-1"):
        pass

    assert not get_agent_gateway().is_session_active(chat_id)
    assert not CancellationRegistry.cancel("turn-1", CancelReason.USER_CANCELLED)


@pytest.mark.asyncio
async def test_the_turn_gives_back_its_session_and_token_when_it_fails(chat_id: str) -> None:
    with pytest.raises(RuntimeError, match="boom"):
        async with server_turn_lease(chat_id, "turn-1"):
            raise RuntimeError("boom")

    assert not get_agent_gateway().is_session_active(chat_id)
    assert not CancellationRegistry.cancel("turn-1", CancelReason.USER_CANCELLED)


@pytest.mark.asyncio
async def test_a_busy_session_is_refused_and_its_holder_is_left_alone(chat_id: str) -> None:
    gateway = get_agent_gateway()
    gateway.reserve_session(chat_id, active_message_id="user-message")

    with pytest.raises(AgentBusyError):
        async with server_turn_lease(chat_id, "turn-1"):
            pytest.fail("the turn must not start on a session another turn holds")

    assert gateway.get_active_message_id(chat_id) == "user-message"
    assert gateway.is_session_active(chat_id)
    assert not CancellationRegistry.cancel("turn-1", CancelReason.USER_CANCELLED)


@pytest.mark.asyncio
async def test_a_draining_app_refuses_the_turn(chat_id: str) -> None:
    gateway = get_agent_gateway()

    with patch.object(gateway, "_draining", True), pytest.raises(AgentDrainingError):
        async with server_turn_lease(chat_id, "turn-1"):
            pytest.fail("the turn must not start while the application drains")

    assert not gateway.is_session_active(chat_id)


@pytest.mark.asyncio
async def test_a_session_a_message_took_after_the_stream_ended_is_not_released(chat_id: str) -> None:
    gateway = get_agent_gateway()

    async with server_turn_lease(chat_id, "turn-1"):
        # The stream ended and cleared its claim; a message took the session before the lease was given back.
        gateway.release_session(chat_id)
        gateway.reserve_session(chat_id, active_message_id="user-message")

    assert gateway.get_active_message_id(chat_id) == "user-message"
    assert gateway.is_session_active(chat_id)


@pytest.mark.asyncio
async def test_a_stopped_turn_leaves_the_background_jobs_of_the_chat_running(chat_id: str) -> None:
    async with live_background_jobs() as jobs:
        job = await jobs.start(chat_session_id(chat_id))

        async with server_turn_lease(chat_id, "turn-1") as token:
            CancellationRegistry.cancel("turn-1", CancelReason.USER_CANCELLED)
            assert token.is_cancelled

        assert job.is_running
        assert not get_agent_gateway().is_session_active(chat_id)


@pytest.mark.asyncio
async def test_a_hold_is_no_turn_so_stop_and_the_emergency_stop_find_nothing_in_it(chat_id: str) -> None:
    gateway = get_agent_gateway()
    tokens_before = CancellationRegistry.get_active_count()

    async with hold_chat(chat_id):
        assert gateway.is_session_active(chat_id)
        assert gateway.get_active_message_id(chat_id) is None
        assert not gateway.interrupt_session(chat_id)
        assert CancellationRegistry.get_active_count() == tokens_before

    assert not gateway.is_session_active(chat_id)


@pytest.mark.asyncio
async def test_a_hold_is_refused_while_a_turn_holds_the_chat_and_that_turn_is_left_alone(chat_id: str) -> None:
    gateway = get_agent_gateway()
    gateway.reserve_session(chat_id, active_message_id="user-message")

    with pytest.raises(AgentBusyError):
        async with hold_chat(chat_id):
            pytest.fail("the hold must not start on a chat a turn holds")

    assert gateway.get_active_message_id(chat_id) == "user-message"
    assert gateway.is_session_active(chat_id)


@pytest.mark.asyncio
async def test_a_hold_gives_the_chat_back_when_its_body_fails(chat_id: str) -> None:
    with pytest.raises(RuntimeError, match="boom"):
        async with hold_chat(chat_id):
            raise RuntimeError("boom")

    assert not get_agent_gateway().is_session_active(chat_id)
