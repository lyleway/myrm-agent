"""Terminals the tests open are closed when the test ends, whatever the test did to them."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.terminal import Terminal, TerminalSize, open_terminal

from ._helpers import WORK_DIR

Spawn = Callable[..., Awaitable[Terminal]]

# What a shell needs to start: the host's PATH and, on Windows, the system variables its programs read.
_ENV_KEYS = frozenset({"PATH", "SYSTEMROOT", "COMSPEC", "PATHEXT", "TEMP", "TMP", "USERPROFILE", "HOME", "LANG"})


def host_env() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if key.upper() in _ENV_KEYS}


@pytest.fixture
async def spawn() -> AsyncIterator[Spawn]:
    opened: list[Terminal] = []

    async def _spawn(
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        cwd: Path = WORK_DIR,
        size: TerminalSize | None = None,
    ) -> Terminal:
        terminal = await open_terminal(argv, cwd=cwd, env=env if env is not None else host_env(), size=size)
        opened.append(terminal)
        return terminal

    yield _spawn
    for terminal in opened:
        await terminal.close(grace_seconds=0.2)
