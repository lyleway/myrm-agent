"""Start real shell jobs in the background registry the way the bash tool does.

[INPUT]
- myrm_agent_harness.agent.meta_tools.bash._background.registry::BackgroundProcessRegistry (POS: owns the background jobs of a session and stops them)
- myrm_agent_harness.agent.meta_tools.bash._background.types::FinishListener (POS: callback run once when a job has finished)
- myrm_agent_harness.toolkits.code_execution.executors.models::AsyncProcessProtocol (POS: process handle shape the registry reads)
- myrm_agent_harness.utils.os_compat::get_process_group_kwargs (POS: puts a child in its own process group)

[OUTPUT]
- spawn_real_job: start ``sh -c <script>`` in its own process group, register it under a session and return the job pid

[POS]
Harness pytest-only helper for tests that stop real background jobs and then check what is left running.
"""

from __future__ import annotations

import asyncio
from typing import cast

from myrm_agent_harness.agent.meta_tools.bash._background.registry import BackgroundProcessRegistry
from myrm_agent_harness.agent.meta_tools.bash._background.types import FinishListener
from myrm_agent_harness.toolkits.code_execution.executors.models import AsyncProcessProtocol
from myrm_agent_harness.utils.os_compat import get_process_group_kwargs


class _RealProc:
    """A real child behind the handle shape the registry expects (it reads ``_proc.pid``)."""

    def __init__(self, proc: asyncio.subprocess.Process) -> None:
        self._proc = proc
        self.stdout = proc.stdout
        self.stderr = proc.stderr
        self.stdin = proc.stdin

    @property
    def pid(self) -> int:
        return self._proc.pid

    async def wait(self) -> int:
        return await self._proc.wait()


async def spawn_real_job(
    registry: BackgroundProcessRegistry,
    script: str,
    *,
    session_id: str,
    finish_listener: FinishListener | None = None,
) -> int:
    proc = await asyncio.create_subprocess_exec(
        "sh",
        "-c",
        script,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **get_process_group_kwargs(),
    )
    real = _RealProc(proc)
    await registry.register(
        cast(AsyncProcessProtocol, real), command=script, session_id=session_id, finish_listener=finish_listener
    )
    # Another task can only stop the job after the reader has had its first turn; a stop issued before that would
    # cancel a reader that never ran and skip the finish listener.
    await asyncio.sleep(0)
    return real.pid
