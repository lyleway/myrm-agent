"""``CodexRuntime`` through ``RuntimePool`` against a scripted app server: a turn, its thread, the sandbox and the approvals.

What a real Codex cannot be made to show on demand: the thread of a session across server processes, the sandbox the
user configured, and the answers to the server's approval requests. A server that goes wrong is in
``test_codex_runtime_server.py``, stopping in ``test_codex_runtime_stop.py``; what a real Codex does is covered by the
``test_real_codex_*`` tests.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.mcp_servers import StdioMcpServer
from myrm_agent_harness.toolkits.acp.runtime.codex.protocol import MCP_STARTUP_SECONDS
from myrm_agent_harness.toolkits.acp.runtime.codex.wire import as_list, as_obj
from myrm_agent_harness.toolkits.acp.types import AcpErrorCode, CliSessionRecord, RuntimeEventType
from tests.toolkits.acp._brokers import AnsweringBroker
from tests.toolkits.acp._stores import RecordingStore
from tests.toolkits.acp.runtime.codex._real import (
    ended_cleanly,
    error_code_of,
    errors_of,
    failure_of,
    run_turn,
    statuses_of,
    text_of,
)
from tests.toolkits.acp.runtime.codex._scripted import ScriptedServer, ask, command_request, complete, notify, say

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in server is a POSIX shebang script")


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    return path


def _writable_roots(turn: dict[str, object]) -> list[object]:
    """The folders the sandbox policy of a ``turn/start`` request lets the agent write to."""
    return as_list(as_obj(turn["sandboxPolicy"])["writableRoots"])


# -- a turn and its thread ---------------------------------------------------------------------------------------------


async def test_a_turn_streams_what_the_server_says_and_ends_with_done(tmp_path: Path, workspace: Path) -> None:
    server = ScriptedServer(tmp_path / "s", {"turns": [[say("hel"), say("lo"), complete()]]})
    pool = server.pool()
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    assert ended_cleanly(events)
    assert text_of(events) == "hello"
    assert statuses_of(events) == ["starting"]
    assert server.starts()[0]["argv"] == ["app-server"]
    (turn,) = server.received("turn/start")
    assert turn["input"] == [{"type": "text", "text": "do the scripted work", "text_elements": []}]
    assert (turn["approvalPolicy"], turn["sandboxPolicy"]) == ("never", {"type": "readOnly", "networkAccess": False})


async def test_an_agent_registered_as_an_app_server_runs_the_same_way_as_one_stored_as_a_cli(
    tmp_path: Path, workspace: Path
) -> None:
    server = ScriptedServer(tmp_path / "s", {"turns": [[say("hi"), complete()]]})
    pool = server.pool(backend_type="app_server")
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    assert ended_cleanly(events)
    assert text_of(events) == "hi"


async def test_with_somebody_to_ask_a_safe_turn_runs_under_the_read_only_preset(
    tmp_path: Path, workspace: Path
) -> None:
    server = ScriptedServer(tmp_path / "s", {"turns": [[complete()]]})
    pool = server.pool()
    try:
        await run_turn(pool, workspace, broker=AnsweringBroker(True))
    finally:
        await pool.close_all()

    (thread,) = server.received("thread/start")
    (turn,) = server.received("turn/start")
    assert (thread["approvalPolicy"], thread["sandbox"], thread["ephemeral"]) == ("on-request", "read-only", True)
    assert turn["approvalPolicy"] == "on-request"


async def test_a_session_keeps_its_server_and_its_thread_and_another_session_gets_its_own(
    tmp_path: Path, workspace: Path
) -> None:
    server = ScriptedServer(tmp_path / "s", {"turns": [[complete()]]})
    pool = server.pool()
    try:
        for session in ("a", "a", "b"):
            assert ended_cleanly(await run_turn(pool, workspace, session_id=session))
    finally:
        await pool.close_all()

    assert len(server.starts()) == 1
    assert len(server.received("initialize")) == 1
    assert server.received("thread/resume") == []
    assert len(server.received("thread/start")) == 2
    assert [t["threadId"] for t in server.received("turn/start")] == ["thread-1", "thread-1", "thread-2"]


async def test_images_travel_as_local_files_and_never_as_arguments(tmp_path: Path, workspace: Path) -> None:
    server = ScriptedServer(tmp_path / "s", {"turns": [[complete()]]})
    image = tmp_path / "shot.png"
    image.write_bytes(b"png")
    pool = server.pool()
    try:
        await run_turn(pool, workspace, images=[str(image)])
    finally:
        await pool.close_all()

    (turn,) = server.received("turn/start")
    assert turn["input"][1] == {"type": "localImage", "path": str(image)}  # type: ignore[index]
    assert server.starts()[0]["argv"] == ["app-server"]


async def test_the_mcp_servers_of_the_host_are_offered_to_the_thread(tmp_path: Path, workspace: Path) -> None:
    server = ScriptedServer(tmp_path / "s", {"turns": [[complete()]]})
    pool = server.pool(mcp_servers=[StdioMcpServer(name="my-server_1", command="mcp", args=["--x"], env={"A": "b"})])
    try:
        await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    (thread,) = server.received("thread/start")
    assert thread["config"] == {
        "mcp_servers": {
            "my-server_1": {
                "command": "mcp",
                "args": ["--x"],
                "required": True,
                "env": {"A": "b"},
                "startup_timeout_sec": MCP_STARTUP_SECONDS,
            }
        }
    }


async def test_the_notifications_of_another_turn_are_not_this_turns(tmp_path: Path, workspace: Path) -> None:
    other_turn_ends = {
        "notify": {
            "method": "turn/completed",
            "params": {"threadId": "$thread", "turn": {"id": "turn-other", "status": "failed", "items": []}},
        }
    }
    steps = [notify("item/agentMessage/delta", turnId="turn-other", itemId="x", delta="STALE"), other_turn_ends]
    server = ScriptedServer(tmp_path / "s", {"turns": [[*steps, say("real"), complete()]]})
    pool = server.pool()
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    assert ended_cleanly(events)
    assert text_of(events) == "real"


async def test_a_failed_turn_ends_with_one_error_that_carries_the_servers_words(
    tmp_path: Path, workspace: Path
) -> None:
    failure = {"message": "The usage limit was reached", "codexErrorInfo": "usageLimitExceeded"}
    server = ScriptedServer(tmp_path / "s", {"turns": [[say("par"), complete("failed", failure)]]})
    pool = server.pool()
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    assert error_code_of(events) is AcpErrorCode.UNKNOWN
    assert failure_of(errors_of(events)[0]).message == "The usage limit was reached"
    assert RuntimeEventType.DONE not in [e.type for e in events]


# -- the thread of a session across processes ------------------------------------------------------------------------------


async def test_a_thread_recorded_for_another_directory_is_left_and_the_conversation_starts_over(
    tmp_path: Path, workspace: Path
) -> None:
    store = RecordingStore()
    store.records["chat-1"] = CliSessionRecord("thread-9", str(tmp_path / "elsewhere"))
    server = ScriptedServer(tmp_path / "s", {"turns": [[complete()]]})
    pool = server.pool(store=store)
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    assert ended_cleanly(events)
    assert "session_workspace_changed" in statuses_of(events)
    assert server.received("thread/resume") == []
    assert store.records["chat-1"].cli_session_id == "thread-1"


async def test_a_thread_the_server_no_longer_knows_is_replaced_and_the_record_follows(
    tmp_path: Path, workspace: Path
) -> None:
    store = RecordingStore()
    store.records["chat-1"] = CliSessionRecord("thread-old", str(workspace.resolve()))
    server = ScriptedServer(tmp_path / "s", {"resume": "unknown", "turns": [[complete()]]})
    pool = server.pool(store=store)
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    assert ended_cleanly(events)
    assert "session_expired" in statuses_of(events)
    assert [r["threadId"] for r in server.received("thread/resume")] == ["thread-old"]
    assert store.records["chat-1"].cli_session_id == "thread-1"


async def test_a_thread_that_fails_to_resume_for_another_reason_is_reported_and_stays_recorded(
    tmp_path: Path, workspace: Path
) -> None:
    store = RecordingStore()
    store.records["chat-1"] = CliSessionRecord("thread-old", str(workspace.resolve()))
    server = ScriptedServer(tmp_path / "s", {"resume": "fail", "turns": [[complete()]]})
    pool = server.pool(store=store)
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    (error,) = errors_of(events)
    assert "the rollout is corrupt" in failure_of(error).message
    assert "session_expired" not in statuses_of(events)
    assert server.received("thread/start") == []
    assert store.records["chat-1"].cli_session_id == "thread-old"


async def test_with_a_store_threads_are_kept_in_the_users_codex_history(tmp_path: Path, workspace: Path) -> None:
    server = ScriptedServer(tmp_path / "s", {"turns": [[complete()]]})
    pool = server.pool(store=RecordingStore())
    try:
        await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    (thread,) = server.received("thread/start")
    assert "ephemeral" not in thread


# -- the sandbox the user configured ---------------------------------------------------------------------------------------


async def test_allow_all_runs_in_the_sandbox_the_user_configured(tmp_path: Path, workspace: Path) -> None:
    settings = {"writable_roots": ["/data"], "network_access": True, "exclude_slash_tmp": True}
    server = ScriptedServer(tmp_path / "s", {"config": {"sandbox_workspace_write": settings}, "turns": [[complete()]]})
    pool = server.pool(mode="allow_all")
    try:
        await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    (read,) = server.received("config/read")
    (turn,) = server.received("turn/start")
    assert read["cwd"] == str(workspace.resolve())
    assert turn["approvalPolicy"] == "never"
    assert turn["sandboxPolicy"] == {
        "type": "workspaceWrite",
        "writableRoots": ["/data"],
        "networkAccess": True,
        "excludeTmpdirEnvVar": False,
        "excludeSlashTmp": True,
    }


async def test_allow_all_adds_the_extra_folders_of_the_turn_to_the_writable_roots(
    tmp_path: Path, workspace: Path
) -> None:
    extra = tmp_path / "extra"
    extra.mkdir()
    settings = {"writable_roots": ["/data"]}
    server = ScriptedServer(tmp_path / "s", {"config": {"sandbox_workspace_write": settings}, "turns": [[complete()]]})
    pool = server.pool(mode="allow_all")
    try:
        events = await run_turn(pool, workspace, roots=[str(extra)])
    finally:
        await pool.close_all()

    (turn,) = server.received("turn/start")
    assert _writable_roots(turn) == ["/data", str(extra)]
    assert ended_cleanly(events)
    assert "roots_not_attached" not in statuses_of(events)


async def test_a_safe_turn_with_extra_folders_stays_read_only_and_asks_about_every_write(
    tmp_path: Path, workspace: Path
) -> None:
    extra = tmp_path / "extra"
    extra.mkdir()
    server = ScriptedServer(tmp_path / "s", {"turns": [[complete()]]})
    pool = server.pool()
    try:
        await run_turn(pool, workspace, roots=[str(extra)])
    finally:
        await pool.close_all()

    (turn,) = server.received("turn/start")
    assert turn["sandboxPolicy"] == {"type": "readOnly", "networkAccess": False}


async def test_the_folders_of_one_turn_are_not_carried_into_the_next(tmp_path: Path, workspace: Path) -> None:
    extra = tmp_path / "extra"
    extra.mkdir()
    server = ScriptedServer(tmp_path / "s", {"turns": [[complete()], [complete()]]})
    pool = server.pool(mode="allow_all")
    try:
        await run_turn(pool, workspace, roots=[str(extra)])
        await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    first, second = server.received("turn/start")
    assert str(extra) in _writable_roots(first)
    assert str(extra) not in _writable_roots(second)


async def test_a_safe_turn_does_not_read_the_users_config(tmp_path: Path, workspace: Path) -> None:
    server = ScriptedServer(tmp_path / "s", {"turns": [[complete()]]})
    pool = server.pool()
    try:
        await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    assert server.received("config/read") == []


# -- the approvals ---------------------------------------------------------------------------------------------------------


async def test_an_approval_request_goes_to_the_broker_and_its_verdict_back_to_the_server(
    tmp_path: Path, workspace: Path
) -> None:
    server = ScriptedServer(tmp_path / "s", {"turns": [[command_request(), command_request(), complete()]]})
    broker = AnsweringBroker(True)
    pool = server.pool()
    try:
        events = await run_turn(pool, workspace, broker=broker)
    finally:
        await pool.close_all()

    assert ended_cleanly(events)
    assert server.answers() == [{"decision": "accept"}, {"decision": "accept"}]
    (first, _second) = broker.asked
    assert (first.agent, first.session_id, first.kind, first.tool_call_id) == ("codex", "chat-1", "execute", "cmd-1")
    assert first.input == {"command": "/bin/zsh -lc 'rm -rf build'", "cwd": "/w", "reason": "clean up"}


@pytest.mark.parametrize(
    ("mode", "broker"),
    [("safe", AnsweringBroker(False)), ("safe", None), ("allow_all", AnsweringBroker(True))],
    ids=["refused", "nobody to ask", "allow_all asks nobody"],
)
async def test_a_request_nobody_allows_is_declined_and_the_turn_goes_on(
    tmp_path: Path, workspace: Path, mode: str, broker: AnsweringBroker | None
) -> None:
    server = ScriptedServer(tmp_path / "s", {"turns": [[command_request(), complete()]]})
    pool = server.pool(mode=mode)  # type: ignore[arg-type]
    try:
        events = await run_turn(pool, workspace, broker=broker)
    finally:
        await pool.close_all()

    assert ended_cleanly(events)
    assert server.answers() == [{"decision": "decline"}]
    if mode == "allow_all":
        assert broker is not None
        assert broker.asked == []


async def test_a_request_the_host_does_not_know_is_answered_with_method_not_found(
    tmp_path: Path, workspace: Path
) -> None:
    server = ScriptedServer(tmp_path / "s", {"turns": [[ask("item/never/heardOf"), complete()]]})
    pool = server.pool()
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    assert ended_cleanly(events)
    assert server.answers() == [{"code": -32601, "message": "Method not supported: item/never/heardOf"}]
