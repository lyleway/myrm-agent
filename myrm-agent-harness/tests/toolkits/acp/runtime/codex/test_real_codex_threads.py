"""A real ``codex app-server``: conversations that continue, logins, failures, images and the host's MCP servers.

Same arrangement as ``test_real_codex_app_server``: the model is scripted (``FakeResponsesApi``), the binary and its
protocol are real. Run with ``-m integration``; a Codex that is not installed skips the tests.
"""

from __future__ import annotations

import asyncio
import base64
import json
import sys
import time
from contextlib import suppress
from pathlib import Path

import psutil
import pytest

from myrm_agent_harness.toolkits.acp.mcp_servers import StdioMcpServer
from myrm_agent_harness.toolkits.acp.runtime.codex.protocol import MCP_STARTUP_SECONDS, THREAD_OPEN_SECONDS
from myrm_agent_harness.toolkits.acp.types import (
    AcpErrorCode,
    CliSessionRecord,
    RuntimeEvent,
    RuntimeEventType,
)
from tests.toolkits.acp._brokers import AnsweringBroker
from tests.toolkits.acp._fake_model_apis import FakeResponsesApi, ToolCall
from tests.toolkits.acp._stores import RecordingStore
from tests.toolkits.acp.runtime.codex._real import (
    codex_pool,
    echo_mcp_server,
    ended_cleanly,
    errors_of,
    failure_of,
    pid_gone,
    run_turn,
    text_of,
    write_codex_home,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform == "win32", reason="the scripted shell command is POSIX"),
]

_UNKNOWN_THREAD = "00000000-0000-4000-8000-000000000000"
# A PNG of one pixel: Codex decodes an image before it sends it, and leaves out one it cannot.
_PIXEL = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg=="
)


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    return path


def _statuses(events: list[RuntimeEvent]) -> list[str]:
    return [str(e.data["status"]) for e in events if e.type is RuntimeEventType.STATUS_UPDATE]


def _descendants_running(script: str) -> list[int]:
    """The pids of this process's descendants started from ``script``; one that exited and is not yet reaped is none."""
    found = []
    for process in psutil.Process().children(recursive=True):
        with suppress(psutil.Error):
            if script in " ".join(process.cmdline()):
                found.append(process.pid)
    return found


async def test_a_conversation_continues_in_a_new_process_from_the_store(tmp_path: Path, workspace: Path) -> None:
    store = RecordingStore()
    async with FakeResponsesApi(final_text="noted") as api:
        env = write_codex_home(tmp_path, api.base_url)
        first = codex_pool(env, store=store)
        try:
            await run_turn(first, workspace, prompt="my secret fruit is plum")
        finally:
            await first.close_all()
        assert set(store.records) == {"chat-1"}

        second = codex_pool(env, store=store)
        try:
            events = await run_turn(second, workspace, prompt="which fruit?")
        finally:
            await second.close_all()

    assert ended_cleanly(events)
    assert not {"session_expired", "session_workspace_changed"} & set(_statuses(events))
    assert "plum" in json.dumps(api.requests[-1])


async def test_a_conversation_continues_in_the_same_process_without_a_store(tmp_path: Path, workspace: Path) -> None:
    async with FakeResponsesApi(final_text="noted") as api:
        pool = codex_pool(write_codex_home(tmp_path, api.base_url))
        try:
            await run_turn(pool, workspace, prompt="my secret fruit is plum")
            events = await run_turn(pool, workspace, prompt="which fruit?")
        finally:
            await pool.close_all()

    assert ended_cleanly(events)
    assert "plum" in json.dumps(api.requests[-1])


async def test_a_thread_the_server_does_not_know_starts_a_fresh_one_and_says_so(
    tmp_path: Path, workspace: Path
) -> None:
    store = RecordingStore()
    store.records["chat-1"] = CliSessionRecord(_UNKNOWN_THREAD, str(workspace.resolve()))
    async with FakeResponsesApi(final_text="hello again") as api:
        pool = codex_pool(write_codex_home(tmp_path, api.base_url), store=store)
        try:
            events = await run_turn(pool, workspace)
        finally:
            await pool.close_all()

    assert ended_cleanly(events)
    assert "session_expired" in _statuses(events)
    assert text_of(events) == "hello again"
    assert store.records["chat-1"].cli_session_id != _UNKNOWN_THREAD


async def test_a_refused_login_fails_the_turn_within_seconds_instead_of_retrying_for_minutes(
    tmp_path: Path, workspace: Path
) -> None:
    async with FakeResponsesApi(fail_status=401) as api:
        pool = codex_pool(write_codex_home(tmp_path, api.base_url, retries=None))
        started = time.monotonic()
        try:
            events = await run_turn(pool, workspace)
        finally:
            await pool.close_all()
        elapsed = time.monotonic() - started

    (error,) = errors_of(events)
    assert failure_of(error).code is AcpErrorCode.AUTH_FAILED
    assert elapsed < 60
    assert len(api.requests) <= 4


async def test_a_failing_model_api_is_reported_as_a_retryable_failure(tmp_path: Path, workspace: Path) -> None:
    async with FakeResponsesApi(fail_status=500) as api:
        pool = codex_pool(write_codex_home(tmp_path, api.base_url))
        try:
            events = await run_turn(pool, workspace)
        finally:
            await pool.close_all()

    (error,) = errors_of(events)
    failure = failure_of(error)
    assert failure.code is AcpErrorCode.UNKNOWN
    assert failure.retryable
    assert failure.message
    assert len(api.requests) == 1


@pytest.mark.parametrize("status", [403, 429], ids=["forbidden", "quota"])
async def test_a_failure_that_is_not_a_refused_login_does_not_send_the_user_to_sign_in(
    tmp_path: Path, workspace: Path, status: int
) -> None:
    # A 403 can be a blocked region or a plan limit and a 429 a quota: the login itself was fine.
    async with FakeResponsesApi(fail_status=status) as api:
        pool = codex_pool(write_codex_home(tmp_path, api.base_url))
        try:
            events = await run_turn(pool, workspace)
        finally:
            await pool.close_all()

    (error,) = errors_of(events)
    failure = failure_of(error)
    assert failure.code is not AcpErrorCode.AUTH_FAILED
    assert failure.message.strip() not in {"", "{}"}


async def test_images_reach_the_model_as_files_not_arguments(tmp_path: Path, workspace: Path) -> None:
    image = tmp_path / "shot.png"
    image.write_bytes(_PIXEL)
    async with FakeResponsesApi(final_text="seen") as api:
        pool = codex_pool(write_codex_home(tmp_path, api.base_url))
        try:
            events = await run_turn(pool, workspace, images=[str(image)])
        finally:
            await pool.close_all()

    assert ended_cleanly(events)
    sent = json.dumps(api.requests)
    assert "input_image" in sent
    assert "data:image/png;base64," in sent


async def test_an_mcp_server_of_the_host_is_offered_asked_about_and_called(tmp_path: Path, workspace: Path) -> None:
    broker = AnsweringBroker(True)
    call = ToolCall("ping", {"text": "hi"}, namespace="mcp__echo")
    async with FakeResponsesApi(calls=[call]) as api:
        pool = codex_pool(write_codex_home(tmp_path, api.base_url), mcp_servers=[echo_mcp_server()])
        try:
            events = await run_turn(pool, workspace, broker=broker)
        finally:
            await pool.close_all()

    assert ended_cleanly(events)
    (request,) = broker.asked
    assert (request.tool_name, request.input) == ("mcp__echo__ping", {"text": "hi"})
    assert "pong:hi" in api.tool_results[0]
    tool_start = next(e for e in events if e.type is RuntimeEventType.TOOL_START)
    assert tool_start.data["tool_name"] == "mcp__echo__ping"


def _offers_the_echo_server(request: dict[str, object]) -> bool:
    """Whether a model request declares the tools of the ``echo`` MCP server (Codex puts them in one namespace)."""
    tools = request["tools"]
    return isinstance(tools, list) and any(isinstance(tool, dict) and tool.get("name") == "mcp__echo" for tool in tools)


async def test_a_thread_the_server_holds_keeps_the_mcp_servers_it_was_opened_with(
    tmp_path: Path, workspace: Path
) -> None:
    store = RecordingStore()
    offered: list[bool] = []
    async with FakeResponsesApi(final_text="ok") as api:
        env = write_codex_home(tmp_path, api.base_url)
        first = codex_pool(env, store=store)
        try:
            for servers in ([echo_mcp_server()], []):
                await run_turn(first, workspace, mcp_servers=servers)
                offered.append(_offers_the_echo_server(api.requests[-1]))
        finally:
            await first.close_all()
        second = codex_pool(env, store=store)
        try:
            await run_turn(second, workspace, mcp_servers=[])
            offered.append(_offers_the_echo_server(api.requests[-1]))
        finally:
            await second.close_all()

    # The second turn names no server but the process still holds the thread; only the new process takes the new set.
    assert offered == [True, True, False]


async def test_an_mcp_server_of_the_host_that_cannot_start_ends_the_turn_saying_which(
    tmp_path: Path, workspace: Path
) -> None:
    broken = StdioMcpServer(name="broken", command=str(tmp_path / "no-such-server"))
    async with FakeResponsesApi() as api:
        pool = codex_pool(write_codex_home(tmp_path, api.base_url), mcp_servers=[broken])
        try:
            events = await run_turn(pool, workspace)
        finally:
            await pool.close_all()

    (error,) = errors_of(events)
    assert "broken" in failure_of(error).message
    # The agent never ran without the tools it was promised.
    assert api.requests == []


async def test_an_mcp_server_of_the_host_that_never_answers_ends_the_turn_naming_it_when_its_startup_wait_is_over(
    tmp_path: Path, workspace: Path
) -> None:
    """The thread waits for every ``required`` server to answer. With a wait of its own that the host's wait outlasts,
    Codex ends the open and says which server it was, and nothing retries that; a Codex that waited longer would leave
    the host to end the turn with a retryable "stopped answering" that names no server (and the retry waits again)."""
    marker = tmp_path / "mcp.pid"
    silent = StdioMcpServer(name="slow", command="/bin/sh", args=["-c", f"echo $$ > {marker}; exec sleep 600"])
    async with FakeResponsesApi() as api:
        pool = codex_pool(write_codex_home(tmp_path, api.base_url), mcp_servers=[silent])
        try:
            # A turn still running 2 s before the host gives up on the thread was waiting for that, not for Codex.
            events = await asyncio.wait_for(run_turn(pool, workspace), THREAD_OPEN_SECONDS - 2)
        finally:
            await pool.close_all()

    (error,) = errors_of(events)
    failure = failure_of(error)
    assert "slow" in failure.message
    assert failure.retryable is False
    assert api.requests == []
    assert await pid_gone(int(marker.read_text()))


async def test_the_mcp_servers_of_a_codex_that_died_on_its_own_are_ended_with_the_close(
    tmp_path: Path, workspace: Path
) -> None:
    """A Codex that is killed (a crash, the out-of-memory killer) leaves the servers it started, each in a group of its own."""
    marker = tmp_path / "mcp.pid"
    silent = StdioMcpServer(name="slow", command="/bin/sh", args=["-c", f"echo $$ > {marker}; exec sleep 600"])
    server = 0
    async with FakeResponsesApi() as api:
        pool = codex_pool(write_codex_home(tmp_path, api.base_url), mcp_servers=[silent])
        turn = asyncio.create_task(run_turn(pool, workspace))
        try:
            async with asyncio.timeout(20):
                while not marker.exists() or not marker.read_text().strip():  # Codex has started it and waits for it
                    await asyncio.sleep(0.05)
            server = int(marker.read_text())
            codex = psutil.Process(server).parent()
            assert codex is not None
            codex.kill()
            events = await asyncio.wait_for(turn, MCP_STARTUP_SECONDS + 8)
            assert errors_of(events)  # the turn ended with the failure of a server that is gone

            await pool.close_all()
            assert await pid_gone(server)
        finally:
            await pool.close_all()
            if server:
                with suppress(psutil.Error):
                    psutil.Process(server).kill()


async def test_the_mcp_servers_of_a_codex_that_is_released_are_gone_with_it(tmp_path: Path, workspace: Path) -> None:
    """Releasing the idle server closes its input; what it started must be gone, whoever ends it."""
    call = ToolCall("ping", {"text": "hi"}, namespace="mcp__echo")
    async with FakeResponsesApi(calls=[call]) as api:
        pool = codex_pool(write_codex_home(tmp_path, api.base_url), mcp_servers=[echo_mcp_server()])
        try:
            assert ended_cleanly(await run_turn(pool, workspace))
            servers = _descendants_running("_echo_mcp_server.py")
            assert servers

            await pool.release_resident()

            for server in servers:
                assert await pid_gone(server)
        finally:
            await pool.close_all()


async def test_an_api_key_logs_in_through_the_server_and_leaves_the_users_own_login_alone(
    tmp_path: Path, workspace: Path
) -> None:
    async with FakeResponsesApi() as api:
        env = write_codex_home(tmp_path, api.base_url, builtin=True)
        own_login = Path(env["CODEX_HOME"]) / "auth.json"
        own_login.write_text(json.dumps({"OPENAI_API_KEY": "sk-the-users-own-key"}))
        pool = codex_pool({**env, "OPENAI_API_KEY": "sk-handed-over"})
        try:
            events = await run_turn(pool, workspace)
        finally:
            await pool.close_all()

    assert ended_cleanly(events)
    assert set(api.authorizations) == {"Bearer sk-handed-over"}
    assert json.loads(own_login.read_text()) == {"OPENAI_API_KEY": "sk-the-users-own-key"}


async def test_a_released_pool_starts_the_server_again_for_the_next_turn(tmp_path: Path, workspace: Path) -> None:
    store = RecordingStore()
    async with FakeResponsesApi(final_text="noted") as api:
        pool = codex_pool(write_codex_home(tmp_path, api.base_url), store=store)
        try:
            await run_turn(pool, workspace, prompt="my secret fruit is plum")
            await pool.release_resident()
            events = await run_turn(pool, workspace, prompt="which fruit?")
        finally:
            await pool.close_all()

    assert ended_cleanly(events)
    assert "plum" in json.dumps(api.requests[-1])
