"""A real Gemini, Qwen, Kimi Code or OpenCode, driven over ACP the way the server drives it, asks the host and does what the
host answers.

The model is scripted (``FakeGeminiApi``, ``FakeOpenAiChatApi``); everything else is real: the binary, the contract
that puts it on ACP and starts it asking, the permission request it sends, the answer the host's policy gives, and what
the agent then does with it (write the file, run the command, or tell the model it was refused). A release that
changes any of those fails here and not in a user's chat. An agent whose contract shows nothing that it asks runs only
the two cases that do not depend on being asked, in ``allow_all``: writing without asking and reading.

Run with ``-m integration``. An agent that is not installed skips its tests, unless ``MYRM_CONTRACT_REQUIRE_CLIS``
names it. No login and no real model are involved.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.types import (
    PermissionMode,
    PermissionRequest,
    PermissionVerdict,
    RuntimeEvent,
    RuntimeEventType,
)
from tests.toolkits.acp._fake_model_apis import ToolCall

from ._real_agents import SCRIPTED_AGENTS, TURN_SECONDS, asking_agents, scripted_pool

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform == "win32", reason="the scripted shell command is POSIX"),
]

_PROMPT = "do the scripted work"


@dataclass(frozen=True)
class _Tools:
    """The tools of one agent, under the names it offers them to the model, and the arguments each takes."""

    write: str
    read: str
    run: str
    edit: str
    # The argument that names the file, and the two that carry the text an edit replaces and puts in its place.
    file_arg: str
    old_arg: str
    new_arg: str
    run_extra: Mapping[str, object] = field(default_factory=dict)
    edit_extra: Mapping[str, object] = field(default_factory=dict)


_TOOLS: dict[str, _Tools] = {
    "gemini": _Tools(
        write="write_file",
        read="read_file",
        run="run_shell_command",
        edit="replace",
        file_arg="file_path",
        old_arg="old_string",
        new_arg="new_string",
        run_extra={"description": "Write the marker file"},
        edit_extra={"instruction": "Rename alpha to omega"},
    ),
    "qwen": _Tools(
        write="write_file",
        read="read_file",
        run="run_shell_command",
        edit="edit",
        file_arg="file_path",
        old_arg="old_string",
        new_arg="new_string",
        run_extra={"description": "Write the marker file"},
    ),
    "kimi": _Tools(
        write="Write",
        read="Read",
        run="Bash",
        edit="Edit",
        file_arg="path",
        old_arg="old_string",
        new_arg="new_string",
        run_extra={"description": "Write the marker file"},
    ),
    "opencode": _Tools(
        write="write",
        read="read",
        run="shell",
        edit="edit",
        file_arg="path",
        old_arg="oldString",
        new_arg="newString",
    ),
    # Pi takes one replacement as flat arguments as well as in its ``edits`` list, which the flat form is converted to.
    "pi": _Tools(
        write="write",
        read="read",
        run="bash",
        edit="edit",
        file_arg="path",
        old_arg="oldText",
        new_arg="newText",
    ),
}
# Only two cases do not depend on being asked; they run every scripted agent in the mode its contract can hold it to.
# The rest need an agent the contract shows asking, which is what ``asking_agents`` picks: none is left out by name.
_AGENT_NAMES = sorted(SCRIPTED_AGENTS)
_ASKING_AGENTS = asking_agents()
# OpenCode writes a file with its own tool once the host has answered, so the host never serves that write.
_SELF_WRITING_AGENTS = frozenset({"opencode"})


class _Broker:
    """The host: answers every request with ``allowed`` (``None``: never answers) and keeps what it was asked."""

    def __init__(self, allowed: bool | None) -> None:
        self._allowed = allowed
        self.asked: list[PermissionRequest] = []
        self.asked_event = asyncio.Event()
        self.withdrawn = False

    async def decide(self, request: PermissionRequest) -> PermissionVerdict:
        self.asked.append(request)
        self.asked_event.set()
        if self._allowed is None:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.withdrawn = True
                raise
        return PermissionVerdict(allowed=bool(self._allowed))


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    return path


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    return path


async def _turn(
    name: str,
    workspace: Path,
    home: Path,
    calls: Sequence[ToolCall],
    *,
    mode: PermissionMode | None = None,
    broker: _Broker | None = None,
) -> list[RuntimeEvent]:
    async with SCRIPTED_AGENTS[name].api(calls=calls) as api:
        pool = scripted_pool(name, api, home, mode)
        events: list[RuntimeEvent] = []
        try:
            async for event in pool.run_turn(name, _PROMPT, "chat-1", workspace=str(workspace), permissions=broker):
                events.append(event)
        finally:
            await pool.close_all()
    return events


def _write(agent: str, path: Path, content: str = "hello") -> ToolCall:
    tools = _TOOLS[agent]
    return ToolCall(tools.write, {tools.file_arg: str(path), "content": content})


def _read(agent: str, path: Path) -> ToolCall:
    tools = _TOOLS[agent]
    return ToolCall(tools.read, {tools.file_arg: str(path)})


def _edit(agent: str, path: Path) -> ToolCall:
    tools = _TOOLS[agent]
    arguments = {tools.file_arg: str(path), tools.old_arg: "alpha", tools.new_arg: "omega", **tools.edit_extra}
    return ToolCall(tools.edit, arguments)


def _shell(agent: str) -> ToolCall:
    tools = _TOOLS[agent]
    return ToolCall(tools.run, {"command": "echo ran > ran.txt", **tools.run_extra})


def _types(events: list[RuntimeEvent]) -> list[RuntimeEventType]:
    return [event.type for event in events]


def _failed_tool_results(events: list[RuntimeEvent]) -> list[RuntimeEvent]:
    return [e for e in events if e.type is RuntimeEventType.TOOL_RESULT and e.data["is_error"]]


def _ended_cleanly(events: list[RuntimeEvent]) -> bool:
    return RuntimeEventType.ERROR not in _types(events) and _types(events)[-1] is RuntimeEventType.DONE


@pytest.mark.parametrize("agent", _ASKING_AGENTS)
async def test_a_new_file_is_created_once_the_host_allows_it(agent: str, workspace: Path, home: Path) -> None:
    broker = _Broker(True)

    events = await _turn(agent, workspace, home, [_write(agent, workspace / "out.txt")], broker=broker)

    assert _ended_cleanly(events)
    assert (workspace / "out.txt").read_text() == "hello"
    assert _failed_tool_results(events) == []
    (request,) = broker.asked
    assert (request.agent, request.session_id, request.kind) == (agent, "chat-1", "edit")
    assert str((workspace / "out.txt").resolve()) in request.paths


@pytest.mark.parametrize("agent", _ASKING_AGENTS)
async def test_a_refused_write_makes_no_file_and_the_turn_still_ends(agent: str, workspace: Path, home: Path) -> None:
    broker = _Broker(False)

    events = await _turn(agent, workspace, home, [_write(agent, workspace / "out.txt")], broker=broker)

    assert _ended_cleanly(events)
    assert not (workspace / "out.txt").exists()
    assert len(broker.asked) == 1
    assert len(_failed_tool_results(events)) == 1


@pytest.mark.parametrize("agent", _AGENT_NAMES)
async def test_allow_all_writes_without_asking_anyone(agent: str, workspace: Path, home: Path) -> None:
    events = await _turn(agent, workspace, home, [_write(agent, workspace / "out.txt")], mode="allow_all")

    assert _ended_cleanly(events)
    assert (workspace / "out.txt").read_text() == "hello"


@pytest.mark.parametrize("agent", _ASKING_AGENTS)
async def test_with_nobody_to_ask_a_safe_agent_cannot_write(agent: str, workspace: Path, home: Path) -> None:
    events = await _turn(agent, workspace, home, [_write(agent, workspace / "out.txt")])

    assert _ended_cleanly(events)
    assert not (workspace / "out.txt").exists()
    assert len(_failed_tool_results(events)) == 1


@pytest.mark.parametrize("agent", _ASKING_AGENTS)
async def test_a_shell_command_asks_as_an_execution_and_runs_once_allowed(
    agent: str, workspace: Path, home: Path
) -> None:
    broker = _Broker(True)

    events = await _turn(agent, workspace, home, [_shell(agent)], broker=broker)

    assert _ended_cleanly(events)
    assert (workspace / "ran.txt").read_text().strip() == "ran"
    (request,) = broker.asked
    assert request.kind == "execute"
    assert "echo ran > ran.txt" in f"{request.title} {request.input}"


@pytest.mark.parametrize("agent", _ASKING_AGENTS)
async def test_a_refused_shell_command_does_not_run(agent: str, workspace: Path, home: Path) -> None:
    broker = _Broker(False)

    events = await _turn(agent, workspace, home, [_shell(agent)], broker=broker)

    assert _ended_cleanly(events)
    assert not (workspace / "ran.txt").exists()
    assert len(broker.asked) == 1


@pytest.mark.parametrize("agent", _AGENT_NAMES)
async def test_reading_a_file_asks_nobody(agent: str, workspace: Path, home: Path) -> None:
    (workspace / "existing.txt").write_text("alpha beta\n")
    broker = _Broker(False)

    events = await _turn(agent, workspace, home, [_read(agent, workspace / "existing.txt")], broker=broker)

    assert _ended_cleanly(events)
    assert broker.asked == []
    assert _failed_tool_results(events) == []


@pytest.mark.parametrize("agent", _ASKING_AGENTS)
async def test_an_existing_file_is_edited_once_the_host_allows_it(agent: str, workspace: Path, home: Path) -> None:
    target = workspace / "existing.txt"
    target.write_text("alpha beta\n")
    broker = _Broker(True)

    events = await _turn(agent, workspace, home, [_read(agent, target), _edit(agent, target)], broker=broker)

    assert _ended_cleanly(events)
    assert target.read_text() == "omega beta\n"
    (request,) = broker.asked
    assert request.kind == "edit"


@pytest.mark.skipif(os.name == "posix" and os.geteuid() == 0, reason="root writes to a read-only file")
@pytest.mark.parametrize("agent", _ASKING_AGENTS)
async def test_a_write_the_host_cannot_make_is_reported_as_a_failure_and_the_turn_ends(
    agent: str, workspace: Path, home: Path, caplog: pytest.LogCaptureFixture
) -> None:
    target = workspace / "kept.txt"
    target.write_text("old\n")
    target.chmod(0o444)
    broker = _Broker(True)
    calls = [_read(agent, target), _write(agent, target, "new\n")]

    events = await _turn(agent, workspace, home, calls, broker=broker)

    assert _ended_cleanly(events)
    assert target.read_text() == "old\n"
    assert len(broker.asked) == 1
    assert len(_failed_tool_results(events)) == 1
    if agent not in _SELF_WRITING_AGENTS:
        # The agent does not try again: the host's write failed once.
        failed_writes = [r for r in caplog.records if r.getMessage().startswith("acp_file_write_failed")]
        assert len(failed_writes) == 1


@pytest.mark.parametrize("agent", _ASKING_AGENTS)
async def test_stopping_a_turn_while_the_host_is_asked_ends_it_without_the_write(
    agent: str, workspace: Path, home: Path
) -> None:
    broker = _Broker(None)

    async with SCRIPTED_AGENTS[agent].api(calls=[_write(agent, workspace / "out.txt")]) as api:
        pool = scripted_pool(agent, api, home)
        events: list[RuntimeEvent] = []

        async def run() -> None:
            async for event in pool.run_turn(agent, _PROMPT, "chat-1", workspace=str(workspace), permissions=broker):
                events.append(event)

        try:
            turn = asyncio.create_task(run())
            await asyncio.wait_for(broker.asked_event.wait(), timeout=TURN_SECONDS)
            await pool.cancel(agent, "chat-1")
            await asyncio.wait_for(turn, timeout=60)
        finally:
            await pool.close_all()

    assert broker.withdrawn
    assert not (workspace / "out.txt").exists()
    assert _ended_cleanly(events)
    assert [e.data["stop_reason"] for e in events if e.type is RuntimeEventType.DONE] == ["cancelled"]
