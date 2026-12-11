"""A Codex thread that starts a conversation is given the earlier messages of the chat; one that continues it is not."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.context_brief import BriefTurn
from myrm_agent_harness.toolkits.acp.runtime.codex.wire import as_list, as_obj
from myrm_agent_harness.toolkits.acp.types import CliSessionRecord, RuntimeEventType
from tests.toolkits.acp._stores import RecordingStore
from tests.toolkits.acp.runtime.codex._real import PROMPT, ended_cleanly, run_turn, statuses_of
from tests.toolkits.acp.runtime.codex._scripted import ScriptedServer, complete, say

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in server is a POSIX shebang script")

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


def _sent(server: ScriptedServer, index: int = 0) -> str:
    """The text a ``turn/start`` request carried as the prompt."""
    turn = server.received("turn/start")[index]
    (item,) = as_list(turn["input"])
    return str(as_obj(item)["text"])


def _is_briefed(text: str, original: str) -> bool:
    return text.startswith("<conversation_history") and text.endswith(f"\n\n{original}")


async def test_a_new_thread_starts_with_the_record_in_front_of_the_prompt_and_the_turn_says_so(
    tmp_path: Path, workspace: Path
) -> None:
    server = ScriptedServer(tmp_path / "s", {"turns": [[say("hi"), complete()]]})
    pool = server.pool()
    earlier = Earlier()
    try:
        events = await run_turn(pool, workspace, history=earlier)
    finally:
        await pool.close_all()

    assert ended_cleanly(events)
    sent = _sent(server)
    assert _is_briefed(sent, PROMPT)
    assert "my name is Ada" in sent and "Nice to meet you, Ada" in sent
    assert earlier.asked == 1
    assert statuses_of(events) == ["starting", "history_relayed"]
    (relayed,) = (e for e in events if e.data.get("status") == "history_relayed")
    assert relayed.type is RuntimeEventType.STATUS_UPDATE and relayed.data["turns"] == 2


async def test_the_next_turn_of_the_same_thread_is_not_asked_for_anything(tmp_path: Path, workspace: Path) -> None:
    server = ScriptedServer(tmp_path / "s", {"turns": [[complete()]]})
    pool = server.pool()
    earlier = Earlier()
    try:
        await run_turn(pool, workspace, history=earlier)
        events = await run_turn(pool, workspace, prompt="and now?", history=earlier)
    finally:
        await pool.close_all()

    assert earlier.asked == 1
    assert _sent(server, 1) == "and now?"
    assert "history_relayed" not in statuses_of(events)


async def test_a_thread_resumed_from_its_rollout_is_not_asked_for_anything(tmp_path: Path, workspace: Path) -> None:
    store = RecordingStore()
    store.records["chat-1"] = CliSessionRecord("thread-9", str(workspace.resolve()))
    server = ScriptedServer(tmp_path / "s", {"turns": [[complete()]]})
    pool = server.pool(store=store)
    earlier = Earlier()
    try:
        events = await run_turn(pool, workspace, history=earlier)
    finally:
        await pool.close_all()

    assert [r["threadId"] for r in server.received("thread/resume")] == ["thread-9"]
    assert earlier.asked == 0
    assert _sent(server) == PROMPT
    assert "history_relayed" not in statuses_of(events)


async def test_a_thread_the_server_no_longer_knows_is_restarted_with_the_record(
    tmp_path: Path, workspace: Path
) -> None:
    store = RecordingStore()
    store.records["chat-1"] = CliSessionRecord("thread-old", str(workspace.resolve()))
    server = ScriptedServer(tmp_path / "s", {"resume": "unknown", "turns": [[complete()]]})
    pool = server.pool(store=store)
    earlier = Earlier()
    try:
        events = await run_turn(pool, workspace, history=earlier)
    finally:
        await pool.close_all()

    assert ended_cleanly(events)
    assert _is_briefed(_sent(server), PROMPT)
    assert earlier.asked == 1
    assert statuses_of(events) == ["starting", "session_expired", "history_relayed"]


async def test_a_thread_recorded_for_another_directory_starts_over_with_the_record(
    tmp_path: Path, workspace: Path
) -> None:
    store = RecordingStore()
    store.records["chat-1"] = CliSessionRecord("thread-9", str(tmp_path / "elsewhere"))
    server = ScriptedServer(tmp_path / "s", {"turns": [[complete()]]})
    pool = server.pool(store=store)
    try:
        events = await run_turn(pool, workspace, history=Earlier())
    finally:
        await pool.close_all()

    assert _is_briefed(_sent(server), PROMPT)
    assert statuses_of(events) == ["starting", "session_workspace_changed", "history_relayed"]


async def test_a_provider_that_fails_costs_the_turn_its_record_and_never_the_turn(
    tmp_path: Path, workspace: Path
) -> None:
    def broken() -> Sequence[BriefTurn]:
        raise RuntimeError("the history store is down")

    server = ScriptedServer(tmp_path / "s", {"turns": [[say("ok"), complete()]]})
    pool = server.pool()
    try:
        events = await run_turn(pool, workspace, history=broken)
    finally:
        await pool.close_all()

    assert ended_cleanly(events)
    assert _sent(server) == PROMPT
    assert "history_relayed" not in statuses_of(events)
