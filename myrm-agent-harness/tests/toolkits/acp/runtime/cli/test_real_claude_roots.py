"""The extra folders of a turn against the real ``claude``: it reads there without asking, and only where the turn says.

The model is scripted (``FakeAnthropicApi``): it asks for one Read of a file outside the working directory and then
reports. Everything else is real: the binary, ``--add-dir``, and the permission prompt it puts to the host for a read
outside the folders it was given. A release that changes how the folders are taken (the flag, how a path with a space
is read, what a resumed conversation keeps) fails here and not in a user's chat.

Run with ``-m integration``. Without the CLI the tests skip, unless ``MYRM_CONTRACT_REQUIRE_CLIS`` names it.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.runtime.cli.runtime import CliRuntime
from myrm_agent_harness.toolkits.acp.types import (
    PermissionRequest,
    PermissionVerdict,
    RuntimeConfig,
    RuntimeEvent,
    RuntimeEventType,
)
from tests.toolkits.acp._fake_anthropic import (
    AnthropicApi,
    Call,
    FakeAnthropicApi,
    Reply,
    Say,
    ScriptedAnthropicApi,
    tool_names,
    tool_results_in,
)
from tests.toolkits.acp.cli_contract import cli_binary

from ._fakes import errors_of, types_of

pytestmark = pytest.mark.integration

_TURN_SECONDS = 60
_SECRET = "the-note-in-the-second-repository"


class _Broker:
    """Refuses every request and records what it was asked."""

    def __init__(self) -> None:
        self.asked: list[PermissionRequest] = []

    async def decide(self, request: PermissionRequest) -> PermissionVerdict:
        self.asked.append(request)
        return PermissionVerdict(allowed=False, message="Not on my watch.")


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    return path


@pytest.fixture
def extra(tmp_path: Path) -> Path:
    """A second repository whose folder name has a space in it, as the folders macOS gives applications do."""
    path = tmp_path / "second repo"
    path.mkdir()
    (path / "note.txt").write_text(_SECRET)
    return path


def _runtime(api: AnthropicApi, tmp_path: Path, workspace: Path) -> CliRuntime:
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True, exist_ok=True)
    config = RuntimeConfig(
        backend_type="cli",
        command=cli_binary("claude"),
        auth_mode="api_key",
        env={
            "ANTHROPIC_API_KEY": "sk-ant-api03-fake",
            "ANTHROPIC_BASE_URL": api.base_url,
            "HOME": str(home),
            "CLAUDE_CONFIG_DIR": str(home / ".claude"),
            "DISABLE_AUTOUPDATER": "1",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        },
        timeout_seconds=_TURN_SECONDS,
        max_turns=3,
    )
    return CliRuntime("claude", config, workspace=str(workspace))


async def _turn(
    runtime: CliRuntime, broker: _Broker, roots: list[str] | None, prompt: str = "read the note"
) -> list[RuntimeEvent]:
    return [event async for event in runtime.run_turn(prompt, "s1", roots=roots, permissions=broker)]


def _read(extra: Path) -> dict[str, object]:
    return {"file_path": str(extra / "note.txt")}


def _reads_in_every_turn(extra: Path) -> Callable[[Mapping[str, object]], Reply]:
    """A model that reads the note once per turn: whenever the conversation ends in a message without a tool result."""

    def script(body: Mapping[str, object]) -> Reply:
        if "Read" in tool_names(body) and not tool_results_in(body):
            return Reply((Call("Read", _read(extra)),))
        return Reply((Say("finished"),))

    return script


async def test_a_file_in_an_extra_folder_is_read_without_asking_the_host(
    tmp_path: Path, workspace: Path, extra: Path
) -> None:
    broker = _Broker()

    async with FakeAnthropicApi("Read", _read(extra)) as api:
        events = await _turn(_runtime(api, tmp_path, workspace), broker, [str(extra)])

    assert errors_of(events) == []
    assert types_of(events)[-1] is RuntimeEventType.DONE
    assert broker.asked == []
    (result,) = api.tool_results
    assert not result.get("is_error")
    assert _SECRET in json.dumps(result)


async def test_the_same_read_without_the_folder_is_put_to_the_host(
    tmp_path: Path, workspace: Path, extra: Path
) -> None:
    broker = _Broker()

    async with FakeAnthropicApi("Read", _read(extra)) as api:
        events = await _turn(_runtime(api, tmp_path, workspace), broker, None)

    assert errors_of(events) == []
    (request,) = broker.asked
    assert (request.tool_name, request.kind) == ("Read", "read")
    (result,) = api.tool_results
    assert result.get("is_error") is True
    assert _SECRET not in json.dumps(result)


async def test_the_model_is_told_about_the_folder_only_when_the_turn_names_it(
    tmp_path: Path, workspace: Path, extra: Path
) -> None:
    broker = _Broker()

    async with FakeAnthropicApi("Read", _read(extra), final_text="nothing to read") as with_folder:
        await _turn(_runtime(with_folder, tmp_path / "a", workspace), broker, [str(extra)], "hello")
    async with FakeAnthropicApi("Read", _read(extra), final_text="nothing to read") as without:
        await _turn(_runtime(without, tmp_path / "b", workspace), broker, None, "hello")

    assert str(extra) in json.dumps(with_folder.requests[0])
    assert str(extra) not in json.dumps(without.requests[0].get("system"))


async def test_a_resumed_turn_that_names_the_folder_again_reads_there_without_asking(
    tmp_path: Path, workspace: Path, extra: Path
) -> None:
    broker = _Broker()

    async with ScriptedAnthropicApi(_reads_in_every_turn(extra)) as api:
        runtime = _runtime(api, tmp_path, workspace)
        first = await _turn(runtime, broker, [str(extra)], "first")
        second = await _turn(runtime, broker, [str(extra)], "second")

    assert errors_of(first) == [] and errors_of(second) == []
    assert broker.asked == []
    reads = [block for body in api.requests for block in tool_results_in(body)]
    assert len(reads) == 2
    assert not any(block.get("is_error") for block in reads)


async def test_a_resumed_turn_that_stops_naming_the_folder_is_asked_about_it_again(
    tmp_path: Path, workspace: Path, extra: Path
) -> None:
    broker = _Broker()

    async with ScriptedAnthropicApi(_reads_in_every_turn(extra)) as api:
        runtime = _runtime(api, tmp_path, workspace)
        await _turn(runtime, broker, [str(extra)], "first")
        assert broker.asked == []
        second = await _turn(runtime, broker, None, "second")

    assert errors_of(second) == []
    (request,) = broker.asked
    assert request.tool_name == "Read"
