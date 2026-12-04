"""A turn's file changes all reach the snapshot file its message id names, whichever tool call or run made them.

An undo reads that file back, so a change missing from it stays in place when the turn is undone. Every tool call of a run
executes in a task of its own, and a turn that parked at an approval goes on in a second run under the same message id. The runs
below are real ``BaseAgent.run`` calls with the real file tools and observers; only the model is scripted. The undo is the one a
later request makes: a store of its own, loaded from the disk.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

from myrm_agent_harness.agent.meta_tools.file_ops.file_edit_tool import create_file_edit_tool
from myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool import create_file_read_tool
from myrm_agent_harness.agent.meta_tools.file_ops.file_write_tool import create_file_write_tool
from myrm_agent_harness.agent.meta_tools.file_ops.observers import snapshot_observer
from myrm_agent_harness.agent.meta_tools.file_ops.observers.snapshot_observer import SnapshotOp, SnapshotStore
from myrm_agent_harness.agent.meta_tools.file_ops.revert_service import RevertService
from myrm_agent_harness.core.context_vars import workspace_root_var
from tests.agent.middlewares.test_run_workspace import (
    _no_published_tools,  # noqa: F401  (autouse fixture of the shared run harness)
    _RecordingModel,
    _run,
    _script,
    _Workspace,
)

_SEED = "line_a\nline_b\nline_c\n"
_TURN = "r-turn-1"


def _write(name: str, content: str, call_id: str) -> dict[str, object]:
    return {"name": "file_write_tool", "args": {"path": name, "content": content}, "id": call_id}


def _read(name: str, call_id: str) -> dict[str, object]:
    return {"name": "file_read_tool", "args": {"paths": [name]}, "id": call_id}


def _edit(name: str, old: str, new: str, call_id: str) -> dict[str, object]:
    return {
        "name": "file_edit_tool",
        "args": {"path": name, "edits": [{"old_str": old, "new_str": new}]},
        "id": call_id,
    }


@pytest.fixture(autouse=True)
def fresh_store() -> Iterator[None]:
    SnapshotStore.reset()
    yield
    SnapshotStore.reset()


class _Chat:
    """A chat workspace holding the seed file, and the runs and the undo the tests make in it."""

    def __init__(self, root: Path) -> None:
        self.workspace = _Workspace(root)
        self.root = self.workspace.path
        self.session_id = str(self.workspace.context["session_id"])
        self.seed = self.root / "seed.txt"
        self.seed.write_text(_SEED, encoding="utf-8")

    async def run(self, model: _RecordingModel, message_id: str = _TURN) -> None:
        """One run of the file tools under ``message_id``, ended once the snapshots it scheduled are on the disk."""
        tools = [create_file_write_tool(), create_file_read_tool(), create_file_edit_tool()]
        await _run(self.workspace.agent(model, tools), "do the steps", self.workspace, message_id=message_id)
        await asyncio.gather(*snapshot_observer._persist_tasks)

    async def persisted(self, message_id: str = _TURN) -> set[tuple[str, SnapshotOp]]:
        loaded = dict(await SnapshotStore.load_from_disk(str(self.root), self.session_id))
        return {(snap.path, snap.operation) for snap in loaded.get(message_id, [])}

    async def undo(self, message_id: str = _TURN) -> None:
        SnapshotStore.reset()
        assert await SnapshotStore.get().merge_session_from_disk(str(self.root), self.session_id)
        token = workspace_root_var.set(str(self.root))
        try:
            result = await RevertService.revert_message(self.session_id, message_id)
        finally:
            workspace_root_var.reset(token)
        assert result.warnings == []


async def test_the_changes_of_every_tool_call_of_a_turn_are_kept(tmp_path: Path) -> None:
    chat = _Chat(tmp_path)

    await chat.run(
        _script(
            _write("created.txt", "NEW\n", "w1"), _read("seed.txt", "r1"), _edit("seed.txt", "line_b", "EDITED", "e1")
        )
    )

    assert await chat.persisted() == {("created.txt", SnapshotOp.CREATE), ("seed.txt", SnapshotOp.MODIFY)}


async def test_an_undo_of_a_turn_of_several_calls_puts_every_file_back(tmp_path: Path) -> None:
    chat = _Chat(tmp_path)
    await chat.run(
        _script(
            _write("created.txt", "NEW\n", "w1"), _read("seed.txt", "r1"), _edit("seed.txt", "line_b", "EDITED", "e1")
        )
    )

    await chat.undo()

    assert not (chat.root / "created.txt").exists()
    assert chat.seed.read_text(encoding="utf-8") == _SEED


async def test_a_file_edited_by_two_calls_goes_back_to_its_text_before_the_turn(tmp_path: Path) -> None:
    chat = _Chat(tmp_path)
    await chat.run(
        _script(
            _read("seed.txt", "r1"),
            _edit("seed.txt", "line_b", "FIRST", "e1"),
            _edit("seed.txt", "line_c", "SECOND", "e2"),
        )
    )
    assert chat.seed.read_text(encoding="utf-8") == "line_a\nFIRST\nSECOND\n"

    await chat.undo()

    assert chat.seed.read_text(encoding="utf-8") == _SEED


async def test_calls_made_in_one_model_step_are_all_kept(tmp_path: Path) -> None:
    chat = _Chat(tmp_path)
    both = AIMessage(content="", tool_calls=[_write("a.txt", "A\n", "wa"), _write("b.txt", "B\n", "wb")])

    await chat.run(_RecordingModel(responses=[both, AIMessage(content="done")]))

    assert await chat.persisted() == {("a.txt", SnapshotOp.CREATE), ("b.txt", SnapshotOp.CREATE)}


async def test_a_turn_that_goes_on_in_a_second_run_keeps_the_changes_of_both_runs(tmp_path: Path) -> None:
    """An approval resumes the turn that asked for it under its own message id, in a run with a store of its own."""
    chat = _Chat(tmp_path)

    await chat.run(_script(_write("before.txt", "1\n", "w1")))
    await chat.run(_script(_write("after.txt", "2\n", "w2")))

    assert await chat.persisted() == {("before.txt", SnapshotOp.CREATE), ("after.txt", SnapshotOp.CREATE)}
