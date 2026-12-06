"""Stubs shared by the skill market install tests: an awaitable mock, the arguments it was last awaited with, a finished download and a SKILL.md document.

[INPUT]
- myrm_agent_harness.agent.skills.market.installers.base: `InstalledSkillFiles`, `SourceRevision`

[OUTPUT]
- async_return: a mock coroutine function that returns a fixed value
- last_await: the positional and keyword arguments a mock was last awaited with
- downloaded: the installer download of one skill, optionally with the revision it came from
- skill_md: the SKILL.md document of one skill with the given name and version

[POS]
Shared by the install tests of the skill market service (`tests/agent/skills/market/test_service_install.py`,
`test_service_install_pinned.py`, `test_service_branches.py` and `test_service_install_branches.py`), which replace the
installer's download and the quarantine step with these stubs.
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


def skill_md(name: str = "pdf", version: str = "1.0.0") -> bytes:
    """Build the SKILL.md document of one skill."""
    return f"---\nname: {name}\ndescription: d\nversion: {version}\n---\n# body\n".encode()
