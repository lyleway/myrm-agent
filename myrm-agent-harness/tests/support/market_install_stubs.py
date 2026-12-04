"""Stubs shared by the skill market install tests: an awaitable mock, the arguments it was last awaited with and a finished download.

[INPUT]
- myrm_agent_harness.agent.skills.market.installers.base: `InstalledSkillFiles`, `SourceRevision`

[OUTPUT]
- async_return: a mock coroutine function that returns a fixed value
- last_await: the positional and keyword arguments a mock was last awaited with
- downloaded: the installer download of one skill, optionally with the revision it came from

[POS]
Shared by the install tests of the skill market service (`tests/agent/skills/market/test_service_install.py` and
`test_service_install_pinned.py`), which replace the installer's download and the quarantine step with these stubs.
"""

from __future__ import annotations

from collections.abc import Mapping
from unittest.mock import AsyncMock

from myrm_agent_harness.agent.skills.market.installers.base import InstalledSkillFiles, SourceRevision


def async_return(value: object) -> AsyncMock:
    """Build a coroutine function returning a fixed value."""
    return AsyncMock(return_value=value)


def last_await(mock: AsyncMock) -> tuple[tuple[object, ...], Mapping[str, object]]:
    """The positional and keyword arguments the mock was last awaited with."""
    assert mock.await_args is not None
    return mock.await_args.args, mock.await_args.kwargs


def downloaded(revision: SourceRevision | None = None) -> InstalledSkillFiles:
    """Build the installer download result."""
    return InstalledSkillFiles(
        name="Alpha",
        description="from archive",
        files={"SKILL.md": b"# alpha"},
        revision=revision,
    )
