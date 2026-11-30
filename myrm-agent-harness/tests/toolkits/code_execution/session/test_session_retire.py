"""A retired session ends after the command that runs in it: that command finishes, every other one is refused.

``close()`` kills the shell under a running command; an owner that replaces a shell for a reason the running command
does not care about retires it instead. From the moment of the call the session refuses commands (the one waiting for
the shell and the one that arrives later), and the shell closes when the lock reaches the retirement. Cancelling the
returned task is the owner's shutdown: the shell closes at once. These tests use sessions that run no shell, so each
one picks the moment the running command ends.
"""

from __future__ import annotations

import asyncio

from myrm_agent_harness.toolkits.code_execution.session.command_stream import SESSION_CLOSED_BEFORE_START
from myrm_agent_harness.toolkits.code_execution.session.models import SessionExecutionResult, SessionState
from tests.toolkits.code_execution._session_helpers import GatedSession, let_the_loop_run, state_of

_TICKS = 20


async def _session_running_a_command() -> tuple[GatedSession, asyncio.Task[SessionExecutionResult]]:
    session = GatedSession()
    running = asyncio.create_task(session.execute("hold"))
    await let_the_loop_run(_TICKS)
    assert session.ran == ["hold"], "the command has to be running"
    return session, running


async def test_the_running_command_finishes_and_the_session_closes_behind_it() -> None:
    session, running = await _session_running_a_command()

    retiring = session.retire()
    await let_the_loop_run(_TICKS)
    assert not retiring.done(), "the session closed under the command that was running"
    assert state_of(session) != SessionState.TERMINATED

    session.release("hold")
    held = await running
    await retiring

    assert held.success
    assert state_of(session) == SessionState.TERMINATED


async def test_a_command_waiting_when_the_session_is_retired_is_refused_instead_of_run() -> None:
    session, running = await _session_running_a_command()
    waiting = asyncio.create_task(session.execute("later"))
    await let_the_loop_run(_TICKS)

    retiring = session.retire()
    session.release("hold")
    refused = await waiting
    await asyncio.gather(running, retiring)

    assert refused.error == SESSION_CLOSED_BEFORE_START
    assert session.ran == ["hold"], "the refused command reached the shell"


async def test_a_command_that_arrives_after_the_session_was_retired_is_refused() -> None:
    session, running = await _session_running_a_command()
    retiring = session.retire()

    arriving = asyncio.create_task(session.execute("later"))
    await let_the_loop_run(_TICKS)
    session.release("hold")
    late, _, _ = await asyncio.gather(arriving, running, retiring)

    assert late.error == SESSION_CLOSED_BEFORE_START
    assert session.ran == ["hold"], "the refused command reached the shell"


async def test_cancelling_the_retirement_closes_the_session_with_its_command() -> None:
    session, running = await _session_running_a_command()
    retiring = session.retire()
    await let_the_loop_run(_TICKS)

    retiring.cancel()
    await asyncio.gather(retiring, return_exceptions=True)

    assert state_of(session) == SessionState.TERMINATED, "the shutdown left the retired session open"
    session.release("hold")
    await running


async def test_an_idle_session_closes_as_soon_as_it_is_retired() -> None:
    session = GatedSession()

    await session.retire()

    assert state_of(session) == SessionState.TERMINATED


async def test_a_session_is_in_use_while_a_command_runs_or_waits_for_it() -> None:
    session, running = await _session_running_a_command()
    assert session.in_use

    waiting = asyncio.create_task(session.execute("later"))
    await let_the_loop_run(_TICKS)
    session.release("hold")
    await asyncio.gather(running, waiting)

    assert not session.in_use
