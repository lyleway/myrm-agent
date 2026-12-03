"""Real subprocesses for the managed-process tests: a Python snippet run the way the pool runs an agent."""

from __future__ import annotations

import contextlib
import os
import sys
import textwrap

from myrm_agent_harness.toolkits.acp.runtime.process import ManagedProcess, spawn_managed_process

ENV = dict(os.environ)


def python_argv(code: str) -> list[str]:
    return [sys.executable, "-c", textwrap.dedent(code)]


def spawn(code: str, *, stdin_text: str | None = None) -> contextlib.AbstractAsyncContextManager[ManagedProcess]:
    return spawn_managed_process(python_argv(code), env=ENV, cwd=os.getcwd(), stdin_text=stdin_text)


async def collect(process: ManagedProcess) -> list[str]:
    return [line async for line in process.lines() if line is not None]  # no idle tick is asked for, so none arrives
