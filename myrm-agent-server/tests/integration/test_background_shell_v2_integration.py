"""Integration: Background Shell Runtime v2.1 end-to-end harness + REST paths."""

from __future__ import annotations

import asyncio
import shlex
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.tools import BaseTool
from myrm_agent_harness.agent.meta_tools.bash.bash_code_execute_tool import (
    create_bash_code_execute_tool,
)
from myrm_agent_harness.agent.meta_tools.bash.bash_process_tools import (
    create_bash_process_tool,
)
from myrm_agent_harness.api.hooks import (
    count_running_background_shell_jobs,
    get_background_registry,
    set_global_background_job_finish_handler,
)
from myrm_agent_harness.toolkits.code_execution.executors.base import set_executor
from myrm_agent_harness.toolkits.code_execution.workspace.storage_root_bind import (
    bind_workspace_storage_root,
)

from app.services.agent.background_job.background_job_finish_handler import (
    ServerBackgroundJobFinishHandler,
)
from tests.integration.test_background_job_finish_chain import _make_local_executor
from tests.integration.test_background_tasks_rest_api import (
    _build_rest_app,
    _spawn_background,
    _stop_running_jobs,
)


@pytest.fixture(autouse=True)
async def _clear_registry() -> AsyncIterator[None]:
    registry = get_background_registry()
    registry._entries.clear()
    set_global_background_job_finish_handler(ServerBackgroundJobFinishHandler())
    yield
    await _stop_running_jobs()
    registry._entries.clear()
    set_global_background_job_finish_handler(None)


def _session_config(chat_id: str, tmp_path: Path) -> dict[str, object]:
    return {
        "configurable": {
            "context": {
                "session_id": chat_id,
                "workspace_path": str(tmp_path),
                "workspaces_storage_root": str(tmp_path),
            }
        }
    }


# Upper limit for waiting on an event that is expected to happen: the wait ends as soon as it does, so the limit only
# turns a stuck child into a clear failure.
_EVENT_WAIT_S = 30.0

# The child prints one line and then stays silent until the test creates the gate file, so the test decides when it
# exits; the deadline only keeps a child from outliving an aborted test run.
_TICKER_SCRIPT = """\
import pathlib
import sys
import time

print("tick", flush=True)
gate = pathlib.Path(sys.argv[1])
deadline = time.monotonic() + 60
while not gate.exists() and time.monotonic() < deadline:
    time.sleep(0.02)
"""


async def _output_with_first_line(process_tool: BaseTool, pid: int, config: dict[str, object]) -> dict[str, object]:
    """Return the first ``output`` result that holds the child's first line.

    The child prints at the pace of its interpreter start-up, so a read right after the spawn can see nothing.
    """
    deadline = time.monotonic() + _EVENT_WAIT_S
    while time.monotonic() < deadline:
        out = await process_tool.ainvoke({"action": "output", "pid": pid}, config=config)
        content: dict[str, object] = out["content"]  # type: ignore[index]
        if any("tick" in line for line in content["stdout"]):  # type: ignore[attr-defined]
            return content
        await asyncio.sleep(0.05)
    raise AssertionError("the child never printed its first line")


@pytest.mark.integration
@pytest.mark.asyncio
async def test_bash_process_output_and_wait_integration(tmp_path: Path) -> None:
    chat_id = f"v2-wait-{uuid.uuid4().hex[:12]}"
    executor = _make_local_executor(tmp_path)
    set_executor(executor)
    bind_workspace_storage_root(tmp_path)
    config = _session_config(chat_id, tmp_path)

    bash_tool = create_bash_code_execute_tool()
    process_tool = create_bash_process_tool()
    ticker = tmp_path / "ticker.py"
    ticker.write_text(_TICKER_SCRIPT, encoding="utf-8")
    gate = tmp_path / "gate"
    # A job names no absolute interpreter: the bash gate refuses a path outside the workspace, so ``python3`` comes from PATH.
    cmd = f"python3 {shlex.quote(str(ticker))} {shlex.quote(str(gate))}"

    with (
        patch("myrm_agent_harness.utils.event_utils.dispatch_custom_event", AsyncMock()),
    ):
        spawn = await bash_tool.ainvoke(
            {"command": cmd, "reason": "wait integration", "run_in_background": True},
            config=config,
        )

    pid = int(spawn["metadata"]["pid"])
    try:
        content = await _output_with_first_line(process_tool, pid, config)
        assert content["dropped"] is False
        assert content["status"] == "running"
    finally:
        gate.touch()

    wait_result = await process_tool.ainvoke(
        {"action": "wait", "pid": pid, "timeout_seconds": 5},
        config=config,
    )
    assert wait_result["metadata"]["still_running"] is False
    assert wait_result["content"]["exit_code"] == 0  # type: ignore[index]


@pytest.mark.integration
@pytest.mark.asyncio
async def test_auto_yield_whitelist_command(tmp_path: Path) -> None:
    chat_id = f"v2-yield-{uuid.uuid4().hex[:12]}"
    slow_test = tmp_path / "slow_test.py"
    slow_test.write_text("import time\n\ndef test_slow():\n    time.sleep(5)\n", encoding="utf-8")

    executor = _make_local_executor(tmp_path)
    set_executor(executor)
    bind_workspace_storage_root(tmp_path)
    config = _session_config(chat_id, tmp_path)
    bash_tool = create_bash_code_execute_tool()

    with (
        patch("myrm_agent_harness.utils.event_utils.dispatch_custom_event", AsyncMock()),
    ):
        result = await bash_tool.ainvoke(
            {
                "command": f"pytest -q {slow_test}::test_slow",
                "reason": "auto yield integration",
                "yield_after_seconds": 1,
            },
            config=config,
        )

    assert result["metadata"].get("auto_yielded") is True
    assert result["metadata"].get("background") is True or result["metadata"].get("completed_in_yield_window") is True


@pytest.mark.integration
@pytest.mark.asyncio
async def test_rest_preview_redacts_secrets(tmp_path: Path) -> None:
    chat_id = f"v2-redact-{uuid.uuid4().hex[:12]}"
    secret = "sk-live-abcdefghijklmnopqrstuvwxyz"
    cmd = f"printf '%s\\n' {shlex.quote(secret)}"
    pid, job_id = await _spawn_background(tmp_path, chat_id=chat_id, command=cmd, reason="redact integration")

    deadline = time.monotonic() + _EVENT_WAIT_S
    while True:
        entry = get_background_registry().get(pid)
        if entry and entry.last_stdout_tail:
            break
        assert time.monotonic() < deadline, "the job's first stdout line never reached the registry"
        await asyncio.sleep(0.05)

    transport = ASGITransport(app=_build_rest_app())
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get(f"/api/v1/background-tasks/shell:{job_id}")

    assert response.status_code == 200
    preview = response.json()["result_preview"]
    # The captured line has to reach the REST row; without it the check below would pass without inspecting any output.
    assert preview
    assert secret not in preview


@pytest.mark.integration
@pytest.mark.asyncio
async def test_finish_handler_dedupe_integration() -> None:
    from myrm_agent_harness.api.hooks import BackgroundJobFinishResult

    handler = ServerBackgroundJobFinishHandler()
    result = BackgroundJobFinishResult(
        session_id="chat-dedupe-int",
        job_id="f" * 32,
        pid=12345,
        command="pytest -q",
        status="exited",
        exit_code=0,
        error_category=None,
    )

    with (
        patch(
            "app.services.agent.background_job.background_job_finish_handler._resolve_user_locale",
            AsyncMock(return_value="en"),
        ),
        patch(
            "app.services.agent.background_job.background_job_finish_handler.ChatService.append_message",
            AsyncMock(),
        ) as mock_append,
        patch(
            "app.services.agent.background_job.background_job_finish_handler.get_event_bus",
            return_value=AsyncMock(),
        ),
        patch(
            "app.services.agent.goals.goal_wait_background_resume.maybe_resume_goal_after_background_job",
            AsyncMock(),
        ),
    ):
        await handler.on_background_job_finish(result)
        await handler.on_background_job_finish(result)

    mock_append.assert_awaited_once()
    assert ("chat-dedupe-int", "f" * 32) in handler._processed


@pytest.mark.integration
@pytest.mark.asyncio
async def test_count_running_hook_matches_registry(tmp_path: Path) -> None:
    chat_id = f"v2-count-{uuid.uuid4().hex[:12]}"
    sleep_cmd = "sleep 30"
    await _spawn_background(tmp_path, chat_id=chat_id, command=sleep_cmd, reason="count hook")
    assert count_running_background_shell_jobs() >= 1
    assert count_running_background_shell_jobs() == get_background_registry().count_running()
