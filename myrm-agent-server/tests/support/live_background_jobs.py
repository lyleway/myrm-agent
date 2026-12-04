"""Real background jobs in a real registry, for tests that must show a job was stopped or left running.

[INPUT]
- myrm_agent_harness.agent.meta_tools.bash._background.registry::BackgroundProcessRegistry (POS: table of the shell jobs a chat started, keyed by the session key of the run that started them)
- myrm_agent_harness.utils.os_compat::get_process_group_kwargs (POS: spawn arguments that give a job its own process group)

[OUTPUT]
- LiveJob: one job's pid, whether its process still runs and the status the registry holds for it
- LiveJobs: the registry ``get_background_registry`` returns while it is open, and ``start`` for a job under a session key
- live_background_jobs: async context manager that opens a ``LiveJobs`` and removes every process it started

[POS]
Server pytest-only helper. A registry stand-in that only records calls cannot tell a job that was stopped from one
that was never looked up, which is how jobs keyed by the session key of a chat survived teardown tests that asked for
the bare chat id. Here the job is a real process under a real registry, so only the right key reaches it.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import cast
from unittest.mock import patch

from myrm_agent_harness.agent.meta_tools.bash._background.registry import BackgroundProcessRegistry
from myrm_agent_harness.toolkits.code_execution.executors.models import AsyncProcessProtocol
from myrm_agent_harness.utils.os_compat import get_process_group_kwargs

# Outlives any test: only a stop ends it.
_JOB_ARGV = (sys.executable, "-c", "import time; time.sleep(600)")


class _SpawnedProcess:
    """A real child behind the handle shape the registry expects: it reads ``_proc.pid`` and the three pipes."""

    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self._proc = process
        self.stdin = process.stdin
        self.stdout = process.stdout
        self.stderr = process.stderr

    @property
    def pid(self) -> int:
        return self._proc.pid

    async def wait(self) -> int:
        return await self._proc.wait()


@dataclass(frozen=True)
class LiveJob:
    registry: BackgroundProcessRegistry
    process: asyncio.subprocess.Process

    @property
    def pid(self) -> int:
        return self.process.pid

    @property
    def is_running(self) -> bool:
        return self.process.returncode is None

    @property
    def status(self) -> str | None:
        info = self.registry.get(self.pid)
        return None if info is None else info.status


class LiveJobs:
    """A registry of its own that ``get_background_registry`` returns while the context is open."""

    def __init__(self) -> None:
        self.registry = BackgroundProcessRegistry()
        self._started: list[LiveJob] = []

    async def start(self, session_id: str) -> LiveJob:
        """A job that runs until something stops it, registered under ``session_id`` as the bash tool registers it."""
        process = await asyncio.create_subprocess_exec(
            *_JOB_ARGV,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **get_process_group_kwargs(),
        )
        await self.registry.register(cast(AsyncProcessProtocol, _SpawnedProcess(process)), command="sleep", session_id=session_id)
        job = LiveJob(self.registry, process)
        self._started.append(job)
        return job

    async def remove_all(self) -> None:
        for job in self._started:
            await self.registry.kill(job.pid, force=True)
            await job.process.wait()


@asynccontextmanager
async def live_background_jobs() -> AsyncIterator[LiveJobs]:
    jobs = LiveJobs()
    try:
        with patch("myrm_agent_harness.api.hooks.get_background_registry", return_value=jobs.registry):
            yield jobs
    finally:
        await jobs.remove_all()
