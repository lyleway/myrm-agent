"""An ACP session that starts a conversation is given the earlier messages of the chat; one that continues it is not.

The scripted agent echoes the prompt it received, so the record in front of the prompt shows in the turn's text.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.context_brief import BriefTurn
from myrm_agent_harness.toolkits.acp.status_updates import ContinuityStatus

from ._fakes import MemorySessionStore, continuity_notices, make_pool, run_turn

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the scripted ACP agent is exercised on POSIX only")

_EARLIER = (BriefTurn("user", "my name is Ada"), BriefTurn("assistant", "Nice to meet you, Ada"))


class Earlier:
    """A history provider that counts how often the runtime asked it."""

    def __init__(self, turns: Sequence[BriefTurn] = _EARLIER) -> None:
        self.turns = turns
        self.asked = 0

    def __call__(self) -> Sequence[BriefTurn]:
        self.asked += 1
        return self.turns


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    return path


@pytest.fixture
def state(tmp_path: Path) -> list[str]:
    return ["--state-file", str(tmp_path / "agent-state.json")]


def _is_briefed(echo: str, original: str) -> bool:
    return echo.startswith("[echo] <conversation_history") and echo.endswith(f"\n\n{original}")


async def test_a_new_session_starts_with_the_record_in_front_of_the_prompt_and_the_turn_says_so(
    workspace: Path,
) -> None:
    pool = make_pool()
    earlier = Earlier()
    try:
        text, events = await run_turn(pool, [], workspace=workspace, prompt="what is my name?", history=earlier)
    finally:
        await pool.close_all()

    assert _is_briefed(text, "what is my name?")
    assert "my name is Ada" in text and "Nice to meet you, Ada" in text
    assert earlier.asked == 1
    (relayed,) = (e for e in events if e.data.get("status") == "history_relayed")
    assert relayed.data["turns"] == 2


async def test_the_next_turn_of_the_same_session_is_not_asked_for_anything(workspace: Path) -> None:
    pool = make_pool()
    earlier = Earlier()
    try:
        await run_turn(pool, [], workspace=workspace, prompt="one", history=earlier)
        text, events = await run_turn(pool, [], workspace=workspace, prompt="two", history=earlier)
    finally:
        await pool.close_all()

    assert text == "[echo] two"
    assert earlier.asked == 1
    assert not any(e.data.get("status") == "history_relayed" for e in events)


async def test_a_session_the_agent_gave_back_after_a_restart_is_not_asked_for_anything(
    workspace: Path, state: list[str]
) -> None:
    pool = make_pool("--resume", *state, session_store=MemorySessionStore())
    earlier = Earlier()
    try:
        await run_turn(pool, [], workspace=workspace, prompt="one", history=earlier)
        await pool.release_resident()
        text, _ = await run_turn(pool, [], workspace=workspace, prompt="/history", history=earlier)
    finally:
        await pool.close_all()

    assert earlier.asked == 1
    # The agent took the plain "/history" for its command, so the resumed turn carried no record of its own.
    assert text.startswith("[history] <conversation_history")


async def test_an_agent_that_cannot_give_a_conversation_back_is_given_the_record_again_after_a_restart(
    workspace: Path,
) -> None:
    pool = make_pool(session_store=MemorySessionStore())
    earlier = Earlier()
    try:
        await run_turn(pool, [], workspace=workspace, prompt="one", history=earlier)
        await pool.release_resident()
        text, _ = await run_turn(pool, [], workspace=workspace, prompt="two", history=earlier)
    finally:
        await pool.close_all()

    assert earlier.asked == 2
    assert _is_briefed(text, "two")


async def test_a_session_that_could_not_take_new_folders_is_replaced_and_given_the_record(
    workspace: Path, tmp_path: Path
) -> None:
    first, second = tmp_path / "r1", tmp_path / "r2"
    first.mkdir()
    second.mkdir()
    pool = make_pool("--roots")
    earlier = Earlier()
    try:
        await run_turn(pool, [], workspace=workspace, prompt="one", roots=[str(first)], history=earlier)
        text, events = await run_turn(pool, [], workspace=workspace, prompt="two", roots=[str(second)], history=earlier)
    finally:
        await pool.close_all()

    assert continuity_notices(events) == [ContinuityStatus.SESSION_EXPIRED]
    assert _is_briefed(text, "two")
    assert earlier.asked == 2


async def test_a_provider_that_fails_costs_the_turn_its_record_and_never_the_turn(workspace: Path) -> None:
    def broken() -> Sequence[BriefTurn]:
        raise RuntimeError("the history store is down")

    pool = make_pool()
    try:
        text, events = await run_turn(pool, [], workspace=workspace, prompt="go", history=broken)
    finally:
        await pool.close_all()

    assert text == "[echo] go"
    assert not any(e.data.get("status") == "history_relayed" for e in events)
