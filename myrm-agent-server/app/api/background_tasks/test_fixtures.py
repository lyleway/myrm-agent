"""Local-only HTTP fixtures for Background Tasks Chrome E2E.

[INPUT]
- app.config.deploy_mode::is_local_mode (POS: local-only route guard)
- myrm_agent_harness.agent.meta_tools.bash.bash_code_execute_tool::create_bash_code_execute_tool (POS: bash spawn)
- myrm_agent_harness.api::set_workspace_root (POS: sets the workspace root of the current async context, which path policy and spill paths resolve against, a background job's output log included)

[OUTPUT]
- seed_shell_fixture: spawn a real harness background shell job on the live server registry; `completed_with_vault` prints enough lines for the job's own output log

[POS]
Background tasks API local test fixture. Enables Chrome E2E to assert panel rows without LLM.
"""

from __future__ import annotations

import asyncio
import shlex
import sys
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from unittest.mock import AsyncMock, patch

from fastapi import APIRouter, HTTPException, Query
from myrm_agent_harness.api import set_workspace_root
from myrm_agent_harness.api.hooks import INPUT_WAIT_IDLE_SECONDS

from app.config.deploy_mode import is_local_mode
from app.config.settings import get_settings
from app.database.dto import ChatCreate
from app.services.agent.agent_service import AgentService
from app.services.chat.chat_service import ChatService

if TYPE_CHECKING:
    from langchain_core.runnables import RunnableConfig
    from myrm_agent_harness.toolkits.code_execution.executors.local.executor import LocalExecutor

router = APIRouter()

_VAULT_SPILL_LINE_COUNT = 85
_SUCCESS_MARKER = "MYRM_E2E_SHELL_SUCCESS"
# Starts a long-lived child inside the job's own process group and exits: the job ends, its child keeps running.
# Background jobs run on a pseudo-terminal whose hang-up reaches a child that was started a moment before the job
# ended, so the child ignores SIGHUP as a daemon started with ``nohup`` does; the ignore is inherited through exec.
_LEFTOVER_SCRIPT = """import signal
import subprocess
import sys

signal.signal(signal.SIGHUP, signal.SIG_IGN)
subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(600)  # {marker}"],
    stdin=subprocess.DEVNULL,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
)
print("MYRM_E2E_LEFTOVER_PARENT_DONE", flush=True)
"""


def _make_local_executor(workspace: Path) -> LocalExecutor:
    from unittest.mock import patch as mock_patch

    from myrm_agent_harness.toolkits.code_execution.config import ExecutionConfig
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
        SandboxStatus(enabled=False, provider_name="null", reason="e2e-fixture"),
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


async def _spawn_shell_fixture(
    *,
    workspace: Path,
    chat_id: str,
    command: str,
) -> int:
    from myrm_agent_harness.agent.meta_tools.bash.bash_code_execute_tool import (
        create_bash_code_execute_tool,
    )
    from myrm_agent_harness.toolkits.code_execution.executors.base import set_executor
    from myrm_agent_harness.toolkits.code_execution.workspace.storage_root_bind import (
        bind_workspace_storage_root,
    )

    workspace.mkdir(parents=True, exist_ok=True)
    executor = _make_local_executor(workspace)
    set_executor(executor)
    bind_workspace_storage_root(workspace)
    set_workspace_root(str(workspace))

    config: RunnableConfig = {
        "configurable": {
            "context": {
                "session_id": chat_id,
                "workspace_path": str(workspace),
                "workspaces_storage_root": str(workspace),
            }
        }
    }
    bash_tool = create_bash_code_execute_tool()
    with (
        patch("myrm_agent_harness.utils.event_utils.dispatch_custom_event", AsyncMock()),
    ):
        spawn_result = await bash_tool.ainvoke(
            {
                "command": command,
                "reason": "background tasks chrome e2e seed",
                "run_in_background": True,
            },
            config=config,
        )
    return int(spawn_result["metadata"]["pid"])


async def _ensure_e2e_chat(chat_id: str, *, workspace_dir: str | None = None) -> None:
    agents, _total = await AgentService.get_agent_list(1, 100)
    agent_id = agents[0].id if agents else None
    await ChatService.create_or_update_chat(
        ChatCreate(
            chat_id=chat_id,
            title="Background shell Chrome E2E",
            agent_id=agent_id,
            messages=[],
        ),
    )
    if workspace_dir:
        await ChatService.update_chat_fields(
            chat_id,
            {"workspace_dir": workspace_dir},
        )


async def _wait_registry_pid(
    pid: int,
    *,
    want_status: str,
    timeout_sec: float = 12.0,
) -> object | None:
    from myrm_agent_harness.api.hooks import get_background_registry

    registry = get_background_registry()
    deadline = time.monotonic() + timeout_sec
    info: object | None = None
    while time.monotonic() < deadline:
        info = registry.get(pid)
        if info is not None and getattr(info, "status", None) == want_status:
            return info
        await asyncio.sleep(0.05)
    return registry.get(pid)


def _backdate_registry_last_output(pid: int, idle_seconds: float) -> None:
    """Local E2E only: force waiting_for_input without wall-clock sleep."""
    from myrm_agent_harness.api.hooks import get_background_registry

    registry = get_background_registry()
    with registry._lock:
        entry = registry._entries.get(pid)
        if entry is None:
            return
        entry.info.last_output_at = time.time() - idle_seconds


@router.post("/test/seed-shell-fixture", include_in_schema=False)
async def seed_shell_fixture(
    mode: Literal[
        "failed",
        "running",
        "running_stdin",
        "running_stdin_waiting",
        "success",
        "completed_with_vault",
        "leftover",
    ] = Query(default="failed"),
) -> dict[str, object]:
    """Local dev/test only: seed a shell background job for Chrome E2E."""
    if not is_local_mode():
        raise HTTPException(status_code=404, detail="Not found")

    chat_id = f"e2e-shell-{uuid.uuid4().hex[:10]}"
    leftover_marker: str | None = None
    settings = get_settings()
    workspace = Path(settings.database.state_dir).expanduser() / "e2e-fixtures" / chat_id
    if mode in {"success", "completed_with_vault"}:
        await _ensure_e2e_chat(chat_id, workspace_dir=str(workspace))

    if mode == "running":
        command = f"{sys.executable} -c \"import time; print('MYRM_E2E_SHELL_RUNNING', flush=True); time.sleep(120)\""
    elif mode == "running_stdin":
        command = (
            f"{sys.executable} -c "
            '"import sys,time; line=sys.stdin.readline(); '
            "print('MYRM_STDIN_ECHO:'+line.strip(), flush=True); time.sleep(120)\""
        )
    elif mode == "running_stdin_waiting":
        command = (
            f"{sys.executable} -c "
            '"import sys,time; line=sys.stdin.readline(); '
            "print('MYRM_STDIN_ECHO:'+line.strip(), flush=True); time.sleep(120)\""
        )
    elif mode == "success":
        command = f"{sys.executable} -c \"print('{_SUCCESS_MARKER}', flush=True)\""
    elif mode == "completed_with_vault":
        command = (
            f"{sys.executable} -c "
            f"\"for i in range({_VAULT_SPILL_LINE_COUNT}): print('MYRM_E2E_VAULT_LINE_' + str(i), flush=True)\""
        )
    elif mode == "leftover":
        leftover_marker = f"MYRM_E2E_LEFTOVER_{uuid.uuid4().hex[:10]}"
        workspace.mkdir(parents=True, exist_ok=True)
        script = workspace / "leave_something_running.py"
        script.write_text(_LEFTOVER_SCRIPT.format(marker=leftover_marker), encoding="utf-8")
        command = f"{sys.executable} {shlex.quote(str(script))}"
    else:
        command = f'{sys.executable} -c "import sys; sys.exit(42)"'

    pid = await _spawn_shell_fixture(workspace=workspace, chat_id=chat_id, command=command)
    if mode == "running_stdin_waiting":
        _backdate_registry_last_output(pid, INPUT_WAIT_IDLE_SECONDS + 5.0)

    from myrm_agent_harness.api.hooks import get_background_registry

    if mode in {"failed", "success", "completed_with_vault", "leftover"}:
        await _wait_registry_pid(pid, want_status="exited")

    info = get_background_registry().get(pid)
    job_id = info.job_id if info is not None else str(pid)
    vault_log_ref = info.vault_log_ref if info is not None else None
    if mode == "completed_with_vault" and not vault_log_ref:
        raise HTTPException(status_code=500, detail="Background job has no output log")

    return {
        "chat_id": chat_id,
        "pid": pid,
        "job_id": job_id,
        "task_id": f"shell:{job_id}",
        "mode": mode,
        "vault_log_ref": vault_log_ref,
        "leftover_marker": leftover_marker,
    }
