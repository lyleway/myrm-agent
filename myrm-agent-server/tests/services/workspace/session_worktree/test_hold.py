"""Keeping a turn from starting in a chat while its folders are changed.

[INPUT]
- app.services.workspace.session_worktree.hold (POS: the hold under test)
- app.services.agent.gateway::get_agent_gateway (POS: where a turn reserves its chat first)

[OUTPUT]
- Coverage that no turn can start while the hold lasts and one can afterwards, that a chat with a turn running or a gateway
  that is draining is refused as busy, and that what the held body raises reaches the caller as it is

[POS]
Giving a chat a copy, or taking it away, changes the directory the next turn works in over several steps; a turn that starts
between them would find it half made.
"""

from __future__ import annotations

import pytest

from app.services.agent.gateway import AgentBusyError, get_agent_gateway
from app.services.agent.turn_lease import hold_chat
from app.services.chat.session_continuity_service import SessionBusyError
from app.services.workspace.session_worktree.hold import hold_chat_folders
from app.services.workspace.session_worktree.types import SessionWorktreeError, SessionWorktreeFailure


def _start_a_turn(chat_id: str) -> None:
    """What every entry that starts a turn does first; the reservation is given back at once."""
    gateway = get_agent_gateway()
    gateway.reserve_session(chat_id)
    gateway.release_if_reserved_only(chat_id)


async def test_a_turn_cannot_start_while_the_folders_are_held_and_can_afterwards() -> None:
    async with hold_chat_folders("chat-held"):
        with pytest.raises(AgentBusyError):
            _start_a_turn("chat-held")

    _start_a_turn("chat-held")


async def test_the_hold_is_given_back_when_the_body_fails() -> None:
    with pytest.raises(RuntimeError):
        async with hold_chat_folders("chat-failed"):
            raise RuntimeError("the change failed")

    _start_a_turn("chat-failed")


async def test_a_chat_with_a_turn_running_is_refused_as_busy() -> None:
    async with hold_chat("chat-running"):
        with pytest.raises(SessionWorktreeError) as refused:
            async with hold_chat_folders("chat-running"):
                pytest.fail("the folders of a busy chat must not be held")

    assert refused.value.reason is SessionWorktreeFailure.CHAT_BUSY


async def test_a_gateway_that_is_draining_refuses_it_as_busy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_agent_gateway(), "_draining", True)

    with pytest.raises(SessionWorktreeError) as refused:
        async with hold_chat_folders("chat-draining"):
            pytest.fail("a draining gateway starts nothing")

    assert refused.value.reason is SessionWorktreeFailure.CHAT_BUSY


@pytest.mark.parametrize("failure", [RuntimeError("the body failed"), SessionBusyError("raised by the body itself")])
async def test_what_the_body_raises_reaches_the_caller_as_it_is(failure: Exception) -> None:
    with pytest.raises(type(failure)) as raised:
        async with hold_chat_folders("chat-body"):
            raise failure

    assert raised.value is failure
