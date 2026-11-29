"""The folders a chat holds beside its workspace are the folders a delegated CLI may work in, from both entries.

The chain is real down to the subprocess (see ``tests.support.delegating_claude``): the folders come from the grants the
chat holds when a turn starts, through ``ExternalAgentsMixin`` -> ``RuntimePool`` -> ``CliRuntime``, and the stand-in
``claude`` records the arguments it was started with. The person grants and takes back folders while a conversation
goes on, so what a turn is given is read when the turn starts, not when the agent was built.
"""

from __future__ import annotations

import asyncio
import contextvars
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from myrm_agent_harness.agent.security.session_access import set_session_access_roots
from myrm_agent_harness.agent.security.types import AccessRoot
from myrm_agent_harness.core.context_vars import access_grants_var, open_access_grants, session_access_roots_var

from app.ai_agents.general_agent.external_agents import ExternalAgentsMixin
from tests.support.delegating_claude import (
    ENTRIES,
    TASK,
    AgentBuilder,
    Call,
    FakeClaude,
)

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in CLI is a POSIX shebang script")

_ADD_DIR = "--add-dir="


def _root(path: Path, *, writable: bool = True) -> AccessRoot:
    return AccessRoot(path=str(path), writable=writable, source="persisted")


def _folders(*names: str, under: Path) -> list[Path]:
    folders = [under / name for name in names]
    for folder in folders:
        folder.mkdir()
    return folders


def _added(call: Call) -> list[str]:
    """The folders the stand-in was told to work in besides its own directory."""
    return [argument[len(_ADD_DIR) :] for argument in call["argv"] if argument.startswith(_ADD_DIR)]


@contextmanager
def chat_holding(*roots: AccessRoot) -> Iterator[None]:
    """The grants a chat holds when a turn starts, seeded as the server does before a run (none of them opened yet)."""
    grants_token = access_grants_var.set(None)
    roots_token = session_access_roots_var.set(roots)
    try:
        yield
    finally:
        session_access_roots_var.reset(roots_token)
        access_grants_var.reset(grants_token)


def _agent_in(workspace: Path | None) -> ExternalAgentsMixin:
    mixin = ExternalAgentsMixin.__new__(ExternalAgentsMixin)
    mixin.declared_allowed_roots = () if workspace is None else (str(workspace),)
    return mixin


def test_only_the_writable_folders_are_handed_over_in_the_order_the_chat_holds_them(tmp_path: Path) -> None:
    workspace, first, readable, second = _folders("workspace", "first", "readable", "second", under=tmp_path)

    with chat_holding(_root(first), _root(readable, writable=False), _root(second)):
        roots = _agent_in(workspace)._delegation_roots()

    # A folder handed to an agent is one it may write in, so a folder granted to read stays out of its reach.
    assert roots == (str(first), str(second))


def test_a_folder_that_is_the_workspace_under_another_spelling_is_not_handed_over(tmp_path: Path) -> None:
    workspace, other = _folders("workspace", "other", under=tmp_path)
    alias = tmp_path / "alias"
    alias.symlink_to(workspace, target_is_directory=True)

    with chat_holding(_root(alias), _root(other)):
        roots = _agent_in(workspace)._delegation_roots()

    assert roots == (str(other),)


def test_a_chat_that_holds_no_extra_folder_hands_over_none(tmp_path: Path) -> None:
    (workspace,) = _folders("workspace", under=tmp_path)

    with chat_holding():
        assert _agent_in(workspace)._delegation_roots() == ()


@pytest.mark.parametrize("entry", sorted(ENTRIES))
async def test_both_entries_start_the_cli_with_the_writable_folders_the_chat_holds(
    entry: str, delegating_agent: AgentBuilder, fake_claude: FakeClaude, tmp_path: Path
) -> None:
    workspace, first, readable, second = _folders("workspace", "first", "readable", "second", under=tmp_path)
    mixin, tools = await delegating_agent((str(workspace),))

    with chat_holding(_root(first), _root(readable, writable=False), _root(second)):
        await ENTRIES[entry](mixin, tools)

    call = fake_claude.only_call()
    assert _added(call) == [str(first), str(second)]
    assert call["cwd"] == str(workspace.resolve())
    assert call["prompt"].rstrip("\n") == TASK


@pytest.mark.parametrize("entry", sorted(ENTRIES))
async def test_a_chat_that_holds_no_extra_folder_starts_the_cli_without_any(
    entry: str, delegating_agent: AgentBuilder, fake_claude: FakeClaude, tmp_path: Path
) -> None:
    (workspace,) = _folders("workspace", under=tmp_path)
    mixin, tools = await delegating_agent((str(workspace),))

    with chat_holding():
        await ENTRIES[entry](mixin, tools)

    assert _added(fake_claude.only_call()) == []


@pytest.mark.parametrize("entry", sorted(ENTRIES))
async def test_a_folder_granted_or_taken_back_between_two_turns_is_in_effect_at_the_next_one(
    entry: str, delegating_agent: AgentBuilder, fake_claude: FakeClaude, tmp_path: Path
) -> None:
    workspace, second = _folders("workspace", "second", under=tmp_path)
    mixin, tools = await delegating_agent((str(workspace),))

    with chat_holding():
        await ENTRIES[entry](mixin, tools)
        set_session_access_roots((_root(second),))
        await ENTRIES[entry](mixin, tools)
        set_session_access_roots(())
        await ENTRIES[entry](mixin, tools)

    # The agent and its tool were built once, before any grant: what each turn is given is read when it starts.
    assert [_added(call) for call in fake_claude.calls()] == [[], [str(second)], []]


async def test_a_folder_granted_during_a_run_reaches_a_tool_call_made_in_a_copy_of_the_context(
    delegating_agent: AgentBuilder, fake_claude: FakeClaude, tmp_path: Path
) -> None:
    workspace, second = _folders("workspace", "second", under=tmp_path)
    mixin, tools = await delegating_agent((str(workspace),))

    with chat_holding():
        grants = open_access_grants(())
        # The graph runs each node in a copy of the context; the approval node writes a grant into the object the
        # run shares, and the tool node, in its own copy, must see it.
        node_context = contextvars.copy_context()
        grants.session = (_root(second),)
        await asyncio.create_task(ENTRIES["tool"](mixin, tools), context=node_context)

    assert _added(fake_claude.only_call()) == [str(second)]


async def test_a_cli_the_host_has_no_dialect_for_runs_in_the_workspace_alone_and_the_turn_says_so(
    delegating_agent: AgentBuilder, fake_claude: FakeClaude, tmp_path: Path
) -> None:
    workspace, second = _folders("workspace", "second", under=tmp_path)
    mixin, _ = await delegating_agent((str(workspace),), program="other-cli")

    with chat_holding(_root(second)):
        events = [event async for event in mixin._direct_delegate_stream("other-cli", TASK)]

    notices = [event for event in events if event.get("step_key") == "delegation_other-cli_roots_not_attached"]
    assert [notice["status"] for notice in notices] == ["completed"]
    call = fake_claude.only_call()
    assert _added(call) == []
    assert call["cwd"] == str(workspace.resolve())
