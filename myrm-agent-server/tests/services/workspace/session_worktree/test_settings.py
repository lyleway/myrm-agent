"""How a new copy is prepared, as the user configured it.

[INPUT]
- app.services.workspace.session_worktree.settings (POS: the stored setting under test)
- a stand-in for the config service that keeps values in memory (POS: this file)

[OUTPUT]
- Coverage that a user who never opened the settings gets the default files, that a stored setting is read back whatever
  junk surrounds it, that blank entries do not survive, and that the command reaches the harness only when it is allowed

[POS]
The command is a shell line the user typed into Settings and runs as them; reading must never invent one from anything else
and the spec for a connection that may not run it must never carry it.
"""

from __future__ import annotations

from app.services.workspace.session_worktree.settings import (
    DEFAULT_SETUP,
    WorktreeSetup,
    load_setup,
    save_setup,
    to_spec,
)
from tests.support.session_worktree_kit import FakeConfig

_KEY = "sessionWorktree.setup.v1"


async def test_a_user_who_never_opened_the_settings_gets_the_default_files_and_no_command(config: FakeConfig) -> None:
    assert await load_setup() == DEFAULT_SETUP
    assert DEFAULT_SETUP.copy == (".env", ".env.local")
    assert DEFAULT_SETUP.link == () and DEFAULT_SETUP.command is None


async def test_what_was_saved_is_read_back(config: FakeConfig) -> None:
    saved = WorktreeSetup(copy=(".env",), link=("node_modules",), command="bun install")

    assert await save_setup(saved) == saved
    assert await load_setup() == saved
    assert config.writes == [(_KEY, "default_device")]


async def test_an_empty_choice_is_kept_and_does_not_fall_back_to_the_defaults(config: FakeConfig) -> None:
    empty = WorktreeSetup(copy=(), link=(), command=None)

    await save_setup(empty)

    assert await load_setup() == empty


async def test_blank_entries_and_things_that_are_not_text_are_dropped_when_reading(config: FakeConfig) -> None:
    config.rows[_KEY] = {"copy": [" .env ", "", "   ", 3, None, ".env.local"], "link": "node_modules", "command": "   "}

    assert await load_setup() == WorktreeSetup(copy=(".env", ".env.local"), link=(), command=None)


async def test_a_command_that_is_not_text_is_no_command(config: FakeConfig) -> None:
    config.rows[_KEY] = {"copy": [], "link": [], "command": ["rm", "-rf", "/"]}

    assert (await load_setup()).command is None


async def test_a_command_is_stripped(config: FakeConfig) -> None:
    config.rows[_KEY] = {"copy": [], "link": [], "command": "  bun install \n"}

    assert (await load_setup()).command == "bun install"


def test_the_spec_carries_the_command_only_when_it_may_run() -> None:
    setup = WorktreeSetup(copy=(".env",), link=("node_modules",), command="bun install")

    allowed, refused = to_spec(setup, with_command=True), to_spec(setup, with_command=False)

    assert (allowed.copy, allowed.link, allowed.command) == ((".env",), ("node_modules",), "bun install")
    assert (refused.copy, refused.link, refused.command) == ((".env",), ("node_modules",), None)
