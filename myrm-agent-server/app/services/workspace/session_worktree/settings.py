"""What preparing a new isolated copy does, as the user configured it.

[INPUT]
- app.services.config.service::config_service (POS: the stored user settings)
- myrm_agent_harness.api.git_workspace::SetupSpec (POS: what a worktree toolkit prepares in a new worktree)

[OUTPUT]
- WorktreeSetup: files to copy, directories to link, and the user's own command
- DEFAULT_SETUP: what a user who never opened the settings gets
- load_setup / save_setup: read and write the stored setting
- to_spec: the harness spec for one run, with or without the command

[POS]
A new copy starts from the last commit, so it lacks what git does not track: ``.env`` files, installed dependencies. The
user lists which files to copy, which directories to link instead of copying (``node_modules``), and a command to run
(``bun install``). The command is a line the user typed into Settings, never one read from a repository.
"""

from __future__ import annotations

from dataclasses import dataclass

from myrm_agent_harness.api.git_workspace import SetupSpec

_CONFIG_KEY = "sessionWorktree.setup.v1"
_DEVICE_ID = "default_device"


@dataclass(frozen=True, slots=True)
class WorktreeSetup:
    copy: tuple[str, ...]
    link: tuple[str, ...]
    command: str | None


DEFAULT_SETUP = WorktreeSetup(copy=(".env", ".env.local"), link=(), command=None)


def _entries(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(item.strip() for item in value if isinstance(item, str) and item.strip())


def _from_value(value: dict[str, object]) -> WorktreeSetup:
    command = value.get("command")
    return WorktreeSetup(
        copy=_entries(value.get("copy")),
        link=_entries(value.get("link")),
        command=(command.strip() or None) if isinstance(command, str) else None,
    )


async def load_setup() -> WorktreeSetup:
    from app.services.config.service import config_service

    record = await config_service.get(_CONFIG_KEY)
    return DEFAULT_SETUP if record is None else _from_value(record.value)


async def save_setup(setup: WorktreeSetup) -> WorktreeSetup:
    from app.services.config.service import config_service

    value: dict[str, object] = {"copy": list(setup.copy), "link": list(setup.link), "command": setup.command}
    record = await config_service.set(config_key=_CONFIG_KEY, value=value, device_id=_DEVICE_ID)
    return _from_value(record.value)


def to_spec(setup: WorktreeSetup, *, with_command: bool) -> SetupSpec:
    """The command is left out for a connection the server does not trust with the machine's shell."""
    return SetupSpec(copy=setup.copy, link=setup.link, command=setup.command if with_command else None)
