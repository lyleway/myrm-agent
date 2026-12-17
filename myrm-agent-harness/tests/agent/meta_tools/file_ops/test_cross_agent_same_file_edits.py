"""Two delegated agents editing one file through the real file tools: no edit is silently lost.

Real chain: the three file tools on a ``LocalExecutor`` and real files, every call made in its own task under the
identity a delegated agent runs with, writes that really await (as on a remote or containerized executor) so that
tasks interleave between a call's read and its write. A second writer meets three layers: the write lock of the path,
the check that the file still is what that writer read, and the refusal of an edit on lines another agent just
changed. Each case is built so that one layer alone decides it, and asserts what ends up on disk and which writer was
turned away. The last cases move the lines another agent changed (an edit above them, a change made outside the file
tools) and check that the refusal follows the text and not the line numbers.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Iterator, Sequence
from pathlib import Path

import pytest
from langchain_core.runnables import RunnableConfig

from myrm_agent_harness.agent.meta_tools.file_ops.core.file_activity_tracker import get_file_activity_tracker
from myrm_agent_harness.agent.meta_tools.file_ops.file_edit_tool import create_file_edit_tool
from myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool import create_file_read_tool
from myrm_agent_harness.agent.meta_tools.file_ops.file_write_tool import create_file_write_tool
from myrm_agent_harness.agent.meta_tools.file_ops.strategies.storage_strategy import StorageBackendStrategy
from myrm_agent_harness.agent.middlewares._session_context import set_is_subagent, set_subagent_task_id
from myrm_agent_harness.toolkits.code_execution import ExecutionConfig
from myrm_agent_harness.toolkits.code_execution.executors.base import reset_executor, set_executor
from myrm_agent_harness.toolkits.code_execution.executors.local import LocalExecutor
from myrm_agent_harness.toolkits.code_execution.utils.workspace_path import WorkspacePathResolver
from myrm_agent_harness.utils.errors import ToolError

_CONFIG = RunnableConfig()
_FILE = "f.txt"
_TEN_LINES = "".join(f"line {n}\n" for n in range(1, 11))
_THIRTY_LINES = "".join(f"line {n}\n" for n in range(1, 31))
_TEN_NEW_LINES = "".join(f"new {n}\n" for n in range(10))
# Lines far enough apart that no edit's line range touches another's.
_EDITS = {"A": ("line 3\n", "line 3 by A\n"), "B": ("line 8\n", "line 8 by B\n")}
_WRITE_LATENCY_SECONDS = 0.05


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setattr(WorkspacePathResolver, "_cached_workspace_root", None)
    get_file_activity_tracker().clear()
    write_file = StorageBackendStrategy.write_file

    async def write_file_after_latency(self: StorageBackendStrategy, path: str, content: str) -> None:
        await asyncio.sleep(_WRITE_LATENCY_SECONDS)
        await write_file(self, path, content)

    monkeypatch.setattr(StorageBackendStrategy, "write_file", write_file_after_latency)
    token = set_executor(LocalExecutor(ExecutionConfig(), workspace_path=str(tmp_path)))
    (tmp_path / _FILE).write_text(_TEN_LINES, encoding="utf-8")
    yield tmp_path
    reset_executor(token)
    get_file_activity_tracker().clear()


async def _as(agent: str | None, call: Awaitable[object]) -> object:
    """Await one tool call in its own task, under the identity of the delegated agent *agent* (the main agent when
    None); a refusal is returned."""

    async def run() -> object:
        set_is_subagent(agent is not None)
        set_subagent_task_id(agent)
        try:
            return await call
        except ToolError as refusal:
            return refusal

    return await asyncio.create_task(run())


def _read(agent: str | None) -> Awaitable[object]:
    return _as(agent, create_file_read_tool().ainvoke({"paths": [_FILE]}, config=_CONFIG))


def _edit(agent: str | None, old: str, new: str) -> Awaitable[object]:
    arguments = {"path": _FILE, "edits": [{"old_str": old, "new_str": new}]}
    return _as(agent, create_file_edit_tool().ainvoke(arguments, config=_CONFIG))


def _refused(outcome: object) -> bool:
    return isinstance(outcome, ToolError)


def _refused_agents(outcomes: Sequence[object]) -> list[str]:
    return [agent for agent, outcome in zip("AB", outcomes, strict=True) if _refused(outcome)]


def _other(agent: str) -> str:
    return "B" if agent == "A" else "A"


def _lines(workspace: Path) -> list[str]:
    return (workspace / _FILE).read_text(encoding="utf-8").splitlines()


async def test_an_edit_made_after_another_agent_changed_the_file_is_refused_and_the_other_edit_stays(
    workspace: Path,
) -> None:
    await _read("A")
    await _read("B")
    assert not _refused(await _edit("A", *_EDITS["A"]))

    # The two edits share no line: only the check that the file is still what B read can turn B away.
    assert _refused(await _edit("B", *_EDITS["B"]))

    assert _lines(workspace)[2] == "line 3 by A"
    assert _lines(workspace)[7] == "line 8"


async def test_an_agent_turned_away_because_the_file_changed_succeeds_with_its_next_edit_without_reading_again(
    workspace: Path,
) -> None:
    await _read("A")
    await _read("B")
    await _edit("A", *_EDITS["A"])

    # The refusal carries the current content and moves what B last read up to it, so B's retry needs no read.
    assert _refused(await _edit("B", *_EDITS["B"]))
    assert not _refused(await _edit("B", *_EDITS["B"]))

    assert _lines(workspace)[2] == "line 3 by A"
    assert _lines(workspace)[7] == "line 8 by B"


async def test_an_edit_on_lines_another_agent_just_changed_is_refused_although_the_file_was_read_after_the_change(
    workspace: Path,
) -> None:
    await _read("A")
    assert not _refused(await _edit("A", "line 2\n", "line 2 by A\n"))
    await _read("B")

    # B's read is current, so the version check passes: only the overlap rule can turn B away.
    assert _refused(await _edit("B", "line 2 by A\n", "line 2 by B\n"))

    assert _lines(workspace)[1] == "line 2 by A"


async def test_an_edit_on_the_line_above_another_agents_edit_goes_through_although_its_old_str_ends_with_a_newline(
    workspace: Path,
) -> None:
    await _read("A")
    assert not _refused(await _edit("A", "line 4\n", "line 4 by A\n"))
    await _read("B")

    assert not _refused(await _edit("B", "line 3\n", "line 3 by B\n"))

    assert _lines(workspace)[2:4] == ["line 3 by B", "line 4 by A"]


async def test_an_edit_that_quotes_a_line_another_agent_changed_but_writes_it_back_as_it_is_goes_through(
    workspace: Path,
) -> None:
    await _read("A")
    assert not _refused(await _edit("A", "line 2\n", "line 2 by A\n"))
    await _read("B")

    # Only line 3 changes: A's line is in B's old_str and stays what it is.
    assert not _refused(await _edit("B", "line 2 by A\nline 3\n", "line 2 by A\nline 3 by B\n"))

    assert _lines(workspace)[1:3] == ["line 2 by A", "line 3 by B"]


async def test_an_edit_that_matches_only_loosely_is_checked_on_the_lines_it_changes_not_on_the_whole_file(
    workspace: Path,
) -> None:
    await _read("A")
    assert not _refused(await _edit("A", "line 9\n", "line 9 by A\n"))
    await _read("B")

    # "line  2" has no exact match; the loose match changes line 2 alone, far from A's line 9.
    assert not _refused(await _edit("B", "line  2", "line 2 by B"))

    assert _lines(workspace)[1] == "line 2 by B"
    assert _lines(workspace)[8] == "line 9 by A"


async def test_an_edit_that_matches_only_loosely_is_refused_when_the_lines_it_changes_were_just_changed(
    workspace: Path,
) -> None:
    await _read("A")
    assert not _refused(await _edit("A", "line 9\n", "line 9 by A\n"))
    await _read("B")

    assert _refused(await _edit("B", "line  9 by A", "line 9 by B"))

    assert _lines(workspace)[8] == "line 9 by A"


async def test_two_agents_that_read_one_version_and_edit_the_same_line_at_once_leave_exactly_one_edit(
    workspace: Path,
) -> None:
    await _read("A")
    await _read("B")

    outcomes = await asyncio.gather(_edit("A", "line 5\n", "line 5 by A\n"), _edit("B", "line 5\n", "line 5 by B\n"))

    refused = _refused_agents(outcomes)
    assert len(refused) == 1
    assert _lines(workspace)[4] == f"line 5 by {_other(refused[0])}"


async def test_two_agents_that_edit_different_lines_at_once_both_edits_end_up_in_the_file_after_the_refused_one_retries(
    workspace: Path,
) -> None:
    await _read("A")
    await _read("B")

    outcomes = await asyncio.gather(_edit("A", *_EDITS["A"]), _edit("B", *_EDITS["B"]))

    refused = _refused_agents(outcomes)
    assert len(refused) == 1
    loser = refused[0]
    assert _EDITS[_other(loser)][1].rstrip("\n") in _lines(workspace)
    assert _EDITS[loser][1].rstrip("\n") not in _lines(workspace)

    assert not _refused(await _edit(loser, *_EDITS[loser]))

    assert _lines(workspace)[2] == "line 3 by A"
    assert _lines(workspace)[7] == "line 8 by B"


async def test_two_agents_creating_the_same_new_file_at_once_leave_the_file_of_exactly_one(workspace: Path) -> None:
    def create(agent: str) -> Awaitable[object]:
        arguments = {"path": "new.txt", "content": f"created by {agent}\n"}
        return _as(agent, create_file_write_tool().ainvoke(arguments, config=_CONFIG))

    outcomes = await asyncio.gather(create("A"), create("B"))

    refused = _refused_agents(outcomes)
    assert len(refused) == 1
    assert (workspace / "new.txt").read_text(encoding="utf-8") == f"created by {_other(refused[0])}\n"


def _use_thirty_lines(workspace: Path) -> None:
    (workspace / _FILE).write_text(_THIRTY_LINES, encoding="utf-8")


async def test_lines_another_agent_edited_are_still_refused_after_a_third_agent_moved_them_and_the_lines_left_behind_are_free(
    workspace: Path,
) -> None:
    _use_thirty_lines(workspace)
    await _read("A")
    assert not _refused(await _edit("A", "line 20\n", "line 20 by A\n"))
    await _read("B")
    # B puts ten lines above A's edit: A's line is line 30 now, and what stood at line 10 sits where A's line was.
    assert not _refused(await _edit("B", "line 2\n", "line 2\n" + _TEN_NEW_LINES))
    await _read("C")

    assert not _refused(await _edit("C", "line 10\n", "line 10 by C\n"))
    await _read("C")
    assert _refused(await _edit("C", "line 20 by A\n", "line 20 by C\n"))

    assert _lines(workspace)[19] == "line 10 by C"
    assert _lines(workspace)[29] == "line 20 by A"


async def test_an_agent_that_adds_a_line_above_its_own_edit_does_not_turn_another_away_from_the_line_that_took_its_place(
    workspace: Path,
) -> None:
    _use_thirty_lines(workspace)
    await _read("A")
    assert not _refused(await _edit("A", "line 20\n", "line 20 by A\n"))
    await _read("A")
    assert not _refused(await _edit("A", "line 1\n", "import os\nline 1\n"))
    await _read("B")

    assert not _refused(await _edit("B", "line 19\n", "line 19 by B\n"))

    assert _lines(workspace)[19:21] == ["line 19 by B", "line 20 by A"]


async def test_an_agent_that_adds_a_line_above_its_own_edit_still_turns_another_away_from_the_line_it_moved_to(
    workspace: Path,
) -> None:
    _use_thirty_lines(workspace)
    await _read("A")
    assert not _refused(await _edit("A", "line 20\n", "line 20 by A\n"))
    await _read("A")
    assert not _refused(await _edit("A", "line 1\n", "import os\nline 1\n"))
    await _read("B")

    assert _refused(await _edit("B", "line 20 by A\n", "line 20 by B\n"))

    assert _lines(workspace)[20] == "line 20 by A"


async def test_a_change_made_outside_the_file_tools_moves_the_refusal_with_the_text_it_protects(
    workspace: Path,
) -> None:
    _use_thirty_lines(workspace)
    await _read("A")
    assert not _refused(await _edit("A", "line 20\n", "line 20 by A\n"))
    # A shell command or a formatter puts ten lines on top; no file tool sees it.
    path = workspace / _FILE
    path.write_text(_TEN_NEW_LINES + path.read_text(encoding="utf-8"), encoding="utf-8")
    await _read("B")

    assert not _refused(await _edit("B", "line 10\n", "line 10 by B\n"))
    await _read("B")
    assert _refused(await _edit("B", "line 20 by A\n", "line 20 by B\n"))

    assert _lines(workspace)[19] == "line 10 by B"
    assert _lines(workspace)[29] == "line 20 by A"


async def test_lines_the_main_agent_adds_above_a_delegated_agents_edit_move_the_refusal_with_that_edit(
    workspace: Path,
) -> None:
    _use_thirty_lines(workspace)
    await _read("A")
    assert not _refused(await _edit("A", "line 20\n", "line 20 by A\n"))
    await _read(None)
    assert not _refused(await _edit(None, "line 2\n", "line 2\n" + _TEN_NEW_LINES))
    await _read("B")

    assert not _refused(await _edit("B", "line 10\n", "line 10 by B\n"))
    await _read("B")
    assert _refused(await _edit("B", "line 20 by A\n", "line 20 by B\n"))

    assert _lines(workspace)[19] == "line 10 by B"
    assert _lines(workspace)[29] == "line 20 by A"
