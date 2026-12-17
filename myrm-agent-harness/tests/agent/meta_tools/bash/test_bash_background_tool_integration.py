"""Integration: bash background spawn + unified bash_process_tool."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.agent.meta_tools.bash._background.registry import (
    get_background_registry,
)
from myrm_agent_harness.agent.meta_tools.bash.bash_code_execute_tool import (
    create_bash_code_execute_tool,
)
from myrm_agent_harness.agent.meta_tools.bash.bash_process_tools import create_bash_process_tool
from myrm_agent_harness.toolkits.code_execution.config import ExecutionConfig
from myrm_agent_harness.toolkits.code_execution.executors.base import set_executor
from myrm_agent_harness.toolkits.code_execution.workspace.storage_root_bind import (
    bind_workspace_storage_root,
)


def _make_local_executor(workspace: Path) -> object:
    from unittest.mock import patch as mock_patch

    from myrm_agent_harness.toolkits.code_execution.executors.local.executor import (
        LocalExecutor,
    )
    from myrm_agent_harness.toolkits.code_execution.sandbox.providers.null import (
        NullProvider,
    )
    from myrm_agent_harness.toolkits.code_execution.sandbox.sandbox_types import (
        SandboxStatus,
    )

    executor = LocalExecutor(ExecutionConfig())
    executor.bind_workspace(str(workspace))
    null_result = (
        NullProvider(),
        SandboxStatus(enabled=False, provider_name="null", reason="test"),
    )
    mock_patch(
        "myrm_agent_harness.toolkits.code_execution.sandbox.detector.detect_sandbox_provider",
        return_value=null_result,
    ).start()
    mock_patch(
        "myrm_agent_harness.toolkits.code_execution.sandbox.detect_sandbox_provider",
        return_value=null_result,
    ).start()
    return executor


@pytest.fixture(autouse=True)
def _stop_sandbox_patches() -> None:
    yield
    import unittest.mock

    unittest.mock.patch.stopall()


@pytest.fixture(autouse=True)
def _clear_background_registry() -> None:
    registry = get_background_registry()
    registry._entries.clear()  # type: ignore[attr-defined]
    yield
    registry._entries.clear()  # type: ignore[attr-defined]


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize("trailing_ampersand", [False, True])
async def test_background_spawn_automount_list_output_kill(tmp_path: Path, trailing_ampersand: bool) -> None:
    """Real background spawn stays manageable even with a trailing ``&``.

    ``run_in_background=true`` combined with a bare trailing ``&`` would make the shell
    return immediately while the real process ran detached, leaving the registered PID
    pointing at an exited shell; the spawn keeps the PID on the real process so
    list/output/kill work.
    """
    executor = _make_local_executor(tmp_path)
    set_executor(executor)
    bind_workspace_storage_root(tmp_path)

    session_id = "bg-integ-session"
    config: dict[str, object] = {
        "configurable": {
            "context": {
                "session_id": session_id,
                "workspace_path": str(tmp_path),
                "workspaces_storage_root": str(tmp_path),
            }
        }
    }
    marker = "BG_INTEGRATION_MARKER"

    bash_tool = create_bash_code_execute_tool()
    process_tool = create_bash_process_tool()

    spawn_cmd = f"{sys.executable} -c \"import sys,time; print('{marker}', flush=True); time.sleep(120)\""
    if trailing_ampersand:
        spawn_cmd += " &"

    with (
        patch(
            "myrm_agent_harness.utils.event_utils.dispatch_custom_event",
            AsyncMock(),
        ),
    ):
        spawn_result = await bash_tool.ainvoke(
            {
                "command": spawn_cmd,
                "reason": "integration background spawn",
                "run_in_background": True,
            },
            config=config,
        )

    assert spawn_result["metadata"]["background"] is True
    pid = int(spawn_result["metadata"]["pid"])

    list_result = await process_tool.ainvoke({"action": "list"}, config=config)
    processes = list_result["content"]["processes"]  # type: ignore[index]
    assert any(p["pid"] == pid for p in processes), (
        "Spawned job must remain registered even when the command had a trailing '&'"
    )

    stdout_found = False
    for _ in range(20):
        out = await process_tool.ainvoke(
            {"action": "output", "pid": pid, "max_lines": 20},
            config=config,
        )
        content = out["content"]
        if isinstance(content, dict) and marker in str(content.get("stdout", "")):
            stdout_found = True
            break
        await asyncio.sleep(0.05)

    assert stdout_found, "Expected background stdout to contain integration marker"

    kill_result = await process_tool.ainvoke(
        {"action": "kill", "pid": pid, "force": False},
        config=config,
    )
    assert kill_result["metadata"]["killed"] is True

    await asyncio.sleep(0.1)
    info = get_background_registry().get(pid)
    assert info is not None
    assert info.status in ("killed", "exited")
