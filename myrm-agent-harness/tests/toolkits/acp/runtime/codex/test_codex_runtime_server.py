"""``CodexRuntime`` through ``RuntimePool`` against a scripted app server that goes wrong, and the login it needs.

A server that dies mid-turn, stays silent, refuses a request or is too old, and the API key handed to it by login. What a
real Codex does is covered by the ``test_real_codex_*`` tests.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.client_identity import ClientIdentity
from myrm_agent_harness.toolkits.acp.runtime import windows_launch
from myrm_agent_harness.toolkits.acp.runtime.codex.protocol import MINIMUM_SERVER_VERSION
from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
from myrm_agent_harness.toolkits.acp.types import AcpErrorCode, RuntimeConfig
from tests.toolkits.acp._stores import RecordingStore
from tests.toolkits.acp.runtime.codex._real import (
    ended_cleanly,
    errors_of,
    failure_of,
    open_connection,
    pid_alive,
    pid_gone,
    run_turn,
)
from tests.toolkits.acp.runtime.codex._scripted import ScriptedServer, complete, say

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in server is a POSIX shebang script")


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    return path


# -- a server that goes wrong ------------------------------------------------------------------------------------------


async def test_a_server_that_dies_mid_turn_is_reported_and_the_next_turn_resumes_on_a_new_one(
    tmp_path: Path, workspace: Path
) -> None:
    store = RecordingStore()
    dying = {"turns": [[say("par"), {"exit": 3, "stderr": "boom: lost the plot"}]]}
    server = ScriptedServer(tmp_path / "s", {"processes": [dying, {"turns": [[say("back"), complete()]]}]})
    pool = server.pool(store=store)
    try:
        first = await run_turn(pool, workspace)
        second = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    (error,) = errors_of(first)
    failure = failure_of(error)
    assert failure.code is AcpErrorCode.PROCESS_CRASHED
    assert failure.retryable
    assert "code 3" in failure.message
    assert "boom: lost the plot" in failure.message
    assert ended_cleanly(second)
    assert len(server.starts()) == 2
    assert [(r["threadId"], r["excludeTurns"]) for r in server.received("thread/resume")] == [("thread-1", True)]


async def test_a_server_that_exits_during_the_handshake_says_why(tmp_path: Path, workspace: Path) -> None:
    server = ScriptedServer(tmp_path / "s", {"handshake": "exit", "exit_code": 7, "stderr": "no codex home"})
    pool = server.pool()
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    (error,) = errors_of(events)
    failure = failure_of(error)
    assert failure.code is AcpErrorCode.PROCESS_CRASHED
    assert "code 7" in failure.message
    assert "no codex home" in failure.message


async def test_a_silent_server_fails_the_handshake_and_is_stopped(
    tmp_path: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("myrm_agent_harness.toolkits.acp.runtime.codex.connection._HANDSHAKE_SECONDS", 3.0)
    server = ScriptedServer(tmp_path / "s", {"silent": ["initialize"]})
    pool = server.pool()
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    (error,) = errors_of(events)
    failure = failure_of(error)
    assert failure.code is AcpErrorCode.PROCESS_CRASHED
    assert "did not answer the handshake" in failure.message
    assert await pid_gone(server.pids()[0])


async def test_a_server_older_than_the_host_speaks_to_ends_the_turn_saying_to_update_it_and_is_stopped(
    tmp_path: Path, workspace: Path
) -> None:
    server = ScriptedServer(tmp_path / "s", {"server_version": "0.1.0"})
    pool = server.pool()
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    (error,) = errors_of(events)
    failure = failure_of(error)
    assert failure.code is AcpErrorCode.PROCESS_CRASHED
    assert not failure.retryable
    assert "0.1.0" in failure.message
    assert ".".join(map(str, MINIMUM_SERVER_VERSION)) in failure.message
    assert "Update Codex" in failure.message
    assert server.received("thread/start") == []
    assert await pid_gone(server.pids()[0])


async def test_a_server_of_the_oldest_version_the_host_speaks_to_is_used(tmp_path: Path, workspace: Path) -> None:
    oldest = ".".join(map(str, MINIMUM_SERVER_VERSION))
    server = ScriptedServer(tmp_path / "s", {"server_version": oldest, "turns": [[complete()]]})
    pool = server.pool()
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    assert ended_cleanly(events)


async def test_the_host_names_itself_to_the_server_and_the_version_is_read_after_that_name(
    tmp_path: Path, workspace: Path, caplog: pytest.LogCaptureFixture
) -> None:
    host = ClientIdentity(name="acme.runner", title="Acme Runner", version="2.0.1")
    server = ScriptedServer(tmp_path / "s", {"turns": [[complete()]]})
    pool = server.pool(client=host)
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    assert ended_cleanly(events)
    (handshake,) = server.received("initialize")
    assert handshake["clientInfo"] == {"name": "acme.runner", "title": "Acme Runner", "version": "2.0.1"}
    assert "codex_server_version_unreadable" not in caplog.text


async def test_a_server_too_old_is_refused_whatever_the_host_names_itself(tmp_path: Path, workspace: Path) -> None:
    host = ClientIdentity(name="acme.runner")
    server = ScriptedServer(tmp_path / "s", {"server_version": "0.100.0", "turns": [[complete()]]})
    pool = server.pool(client=host)
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    (error,) = errors_of(events)
    message = failure_of(error).message
    assert "0.100.0" in message
    assert "Update Codex" in message


async def test_the_connection_knows_the_version_the_server_said(tmp_path: Path, workspace: Path) -> None:
    server = ScriptedServer(tmp_path / "s", {"server_version": "0.200.3"})
    connection = await open_connection(
        str(server.command), {"MOCK_APP_SERVER_SCENARIO": str(server.scenario_path)}, workspace
    )
    try:
        assert connection.version == (0, 200, 3)
    finally:
        await connection.close(graceful=False)


async def test_a_server_that_does_not_say_its_version_is_used_and_noted(
    tmp_path: Path, workspace: Path, caplog: pytest.LogCaptureFixture
) -> None:
    server = ScriptedServer(tmp_path / "s", {"user_agent": "mock", "turns": [[complete()]]})
    pool = server.pool()
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    assert ended_cleanly(events)
    assert "codex_server_version_unreadable" in caplog.text


async def test_a_refused_turn_reports_the_servers_words_and_the_server_stays(tmp_path: Path, workspace: Path) -> None:
    refusal = {"refuse": {"code": -32600, "message": "The model is not available"}}
    server = ScriptedServer(tmp_path / "s", {"turns": [[refusal], [complete()]]})
    pool = server.pool()
    try:
        first = await run_turn(pool, workspace)
        second = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    (error,) = errors_of(first)
    failure = failure_of(error)
    assert failure.code is AcpErrorCode.UNKNOWN
    assert "The model is not available" in failure.message
    assert ended_cleanly(second)
    assert len(server.starts()) == 1


async def test_a_released_pool_stops_the_server_process(tmp_path: Path, workspace: Path) -> None:
    server = ScriptedServer(tmp_path / "s", {"turns": [[complete()]]})
    pool = server.pool()
    try:
        await run_turn(pool, workspace)
        pid = server.pids()[0]
        assert pid_alive(pid)
        await pool.release_resident()
        assert await pid_gone(pid)
        await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    assert len(server.starts()) == 2


async def test_a_released_pool_ends_what_the_server_started(tmp_path: Path, workspace: Path) -> None:
    server = ScriptedServer(tmp_path / "s", {"spawn_child": True, "turns": [[complete()]]})
    pool = server.pool()
    try:
        await run_turn(pool, workspace)
        await pool.release_resident()
        assert await pid_gone(server.pids()[0])
        assert await pid_gone(server.children()[0])
    finally:
        await pool.close_all()


# -- the login -----------------------------------------------------------------------------------------------------------


async def test_an_api_key_is_given_to_the_server_by_login_and_kept_out_of_its_environment(
    tmp_path: Path, workspace: Path
) -> None:
    server = ScriptedServer(tmp_path / "s", {"turns": [[complete()]]})
    pool = server.pool(auth_mode="api_key", env={"OPENAI_API_KEY": "sk-secret", "CODEX_API_KEY": "sk-other"})
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    start = server.starts()[0]
    environment = start["env"]
    assert isinstance(environment, dict)
    assert ended_cleanly(events)
    assert server.received("account/login/start") == [{"type": "apiKey", "apiKey": "sk-secret"}]
    assert not {"OPENAI_API_KEY", "CODEX_API_KEY"} & set(environment)
    assert start["argv"] == ["app-server", "-c", 'cli_auth_credentials_store="ephemeral"']


async def test_a_refused_login_fails_the_start_without_repeating_the_key(tmp_path: Path, workspace: Path) -> None:
    server = ScriptedServer(tmp_path / "s", {"login": "refuse"})
    pool = server.pool(auth_mode="api_key", env={"OPENAI_API_KEY": "sk-secret"})
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    (error,) = errors_of(events)
    failure = failure_of(error)
    assert failure.code is AcpErrorCode.PROCESS_CRASHED
    assert failure.message == "The Codex app server refused the handshake: The key is not valid"


async def test_a_subscription_agent_logs_in_with_nothing(tmp_path: Path, workspace: Path) -> None:
    server = ScriptedServer(tmp_path / "s", {"turns": [[complete()]]})
    pool = server.pool()
    try:
        await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    assert server.received("account/login/start") == []
    assert server.starts()[0]["argv"] == ["app-server"]


# -- a command that cannot be started ----------------------------------------------------------------------------------


async def test_a_batch_file_that_cannot_take_its_arguments_is_refused_and_not_reported_as_not_installed(
    tmp_path: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(windows_launch, "IS_WIN", True)
    agent = tmp_path / "R&D" / "codex.cmd"
    agent.parent.mkdir()
    agent.write_text("@echo off\r\n", encoding="utf-8")
    pool = RuntimePool(max_concurrent=1)
    pool.register("codex", RuntimeConfig(backend_type="app_server", command=str(agent), timeout_seconds=30))
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    (error,) = errors_of(events)
    failure = failure_of(error)
    assert failure.code is AcpErrorCode.PROCESS_CRASHED
    assert not failure.retryable
    assert failure.message.startswith("codex.cmd is a batch file and cmd.exe would read '&'")


async def test_a_command_that_is_not_installed_is_still_the_not_installed_guidance(
    tmp_path: Path, workspace: Path
) -> None:
    pool = RuntimePool(max_concurrent=1)
    pool.register("codex", RuntimeConfig(backend_type="app_server", command=str(tmp_path / "gone"), timeout_seconds=30))
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    (error,) = errors_of(events)
    assert failure_of(error).code is AcpErrorCode.BACKEND_NOT_FOUND
