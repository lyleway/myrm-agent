"""A file-tool call that carries an argument the tool does not declare is served, and its reply names the argument.

Real chain: the three file tools through a ``LocalExecutor`` on real files, called the way the agent loop calls them.
A reply that names nothing for a normal call matters as much as the note: every spelling a tool reads must stay silent.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from langchain_core.messages import ToolMessage
from langchain_core.runnables import RunnableConfig

from myrm_agent_harness.agent.meta_tools.file_ops.file_edit_tool import create_file_edit_tool
from myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool import create_file_read_tool
from myrm_agent_harness.agent.meta_tools.file_ops.file_write_tool import create_file_write_tool
from myrm_agent_harness.toolkits.code_execution import ExecutionConfig
from myrm_agent_harness.toolkits.code_execution.executors.base import reset_executor, set_executor
from myrm_agent_harness.toolkits.code_execution.executors.local import LocalExecutor
from myrm_agent_harness.toolkits.code_execution.utils.workspace_path import WorkspacePathResolver
from myrm_agent_harness.utils.errors import ToolError

_NOTE = "had no effect."


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setattr(WorkspacePathResolver, "_cached_workspace_root", None)
    token = set_executor(LocalExecutor(ExecutionConfig(), workspace_path=str(tmp_path)))
    yield tmp_path
    reset_executor(token)


async def _read(arguments: dict[str, object]) -> object:
    return await create_file_read_tool().ainvoke(arguments, config=RunnableConfig())


async def _edit(arguments: dict[str, object]) -> object:
    return await create_file_edit_tool().ainvoke(arguments, config=RunnableConfig())


async def _write(arguments: dict[str, object]) -> object:
    return await create_file_write_tool().ainvoke(arguments, config=RunnableConfig())


async def test_a_read_that_asks_for_a_range_by_offset_and_limit_is_served_and_told_they_did_nothing(
    workspace: Path,
) -> None:
    (workspace / "a.txt").write_text("alpha\nbeta\n", encoding="utf-8")

    reply = await _read({"paths": ["a.txt"], "offset": 2, "limit": 1})

    assert isinstance(reply, str)
    assert "alpha" in reply
    assert reply.endswith(
        "Note: offset, limit are not supported arguments and had no effect. "
        "file_read_tool accepts: paths, mode, parse_mode, reason."
    )


async def test_a_read_that_returns_content_blocks_gets_the_note_as_one_more_block(workspace: Path) -> None:
    # A document path takes the multimodal route, whose reply is a list of blocks rather than a string.
    (workspace / "broken.docx").write_bytes(b"not a real document")

    reply = await _read({"paths": ["broken.docx"], "pages": "1-2"})

    assert isinstance(reply, list)
    assert reply[-1]["type"] == "text"
    assert reply[-1]["text"].startswith("Note: pages is not a supported argument and had no effect.")
    assert all(block["type"] == "text" for block in reply)


async def test_an_edit_that_carries_verify_command_is_applied_and_told_the_command_did_not_run(workspace: Path) -> None:
    (workspace / "a.txt").write_text("alpha\n", encoding="utf-8")
    await _read({"paths": ["a.txt"]})

    reply = await _edit(
        {"path": "a.txt", "edits": [{"old_str": "alpha", "new_str": "beta"}], "verify_command": "make test"}
    )

    assert (workspace / "a.txt").read_text(encoding="utf-8") == "beta\n"
    assert isinstance(reply, str)
    assert "Successfully replaced text in file: a.txt" in reply
    assert reply.endswith(
        "Note: verify_command is not a supported argument and had no effect. "
        "file_edit_tool accepts: path, edits, reason."
    )


async def test_a_write_names_every_argument_it_did_not_take(workspace: Path) -> None:
    reply = await _write({"path": "new.txt", "content": "x\n", "verify_command": "make test", "timeout": 5})

    assert (workspace / "new.txt").read_text(encoding="utf-8") == "x\n"
    assert isinstance(reply, str)
    assert reply.endswith(
        "Note: verify_command, timeout are not supported arguments and had no effect. "
        "file_write_tool accepts: path, content, reason."
    )


async def test_the_agent_loop_form_of_a_call_carries_the_note_in_the_tool_message(workspace: Path) -> None:
    message = await create_file_write_tool().ainvoke(
        {
            "name": "file_write_tool",
            "args": {"path": "new.txt", "content": "x\n", "verify_command": "make test"},
            "id": "call-1",
            "type": "tool_call",
        },
        config=RunnableConfig(),
    )

    assert isinstance(message, ToolMessage)
    assert isinstance(message.content, str)
    assert "Note: verify_command is not a supported argument" in message.content


async def test_a_call_that_fails_gets_the_failure_alone(workspace: Path) -> None:
    (workspace / "a.txt").write_text("alpha\n", encoding="utf-8")
    await _read({"paths": ["a.txt"]})

    with pytest.raises(ToolError) as failure:
        await _edit({"path": "a.txt", "edits": [{"old_str": "missing", "new_str": "x"}], "verify_command": "make test"})

    assert "not a supported argument" not in failure.value.format_for_llm()


async def test_a_call_with_only_declared_arguments_gets_no_note_from_any_file_tool(workspace: Path) -> None:
    (workspace / "a.txt").write_text("alpha\n", encoding="utf-8")

    replies = [
        await _read({"paths": ["a.txt"], "mode": "all", "parse_mode": None, "reason": "check"}),
        await _edit({"path": "a.txt", "edits": [{"old_str": "alpha", "new_str": "beta"}], "reason": "rename"}),
        await _write({"path": "new.txt", "content": "x\n", "reason": "create"}),
    ]

    assert all(isinstance(reply, str) and _NOTE not in reply for reply in replies)


@pytest.mark.parametrize("spelling", ["path", "file_path", "filePath", "file"])
async def test_a_read_that_names_its_single_path_by_another_spelling_gets_no_note(
    workspace: Path, spelling: str
) -> None:
    (workspace / "a.txt").write_text("alpha\n", encoding="utf-8")

    reply = await _read({spelling: "a.txt"})

    assert isinstance(reply, str)
    assert "alpha" in reply
    assert _NOTE not in reply


@pytest.mark.parametrize(
    "arguments",
    [
        {"path": "a.txt", "old_str": "alpha", "new_str": "beta"},
        {"path": "a.txt", "old_string": "alpha", "new_string": "beta"},
        {"path": "a.txt", "edits": [{"old_string": "alpha", "new_string": "beta"}]},
        {"path": "a.txt", "edits": '[{"old_str": "alpha", "new_str": "beta"}]'},
    ],
)
async def test_an_edit_that_spells_its_texts_another_way_the_tool_reads_gets_no_note(
    workspace: Path, arguments: dict[str, object]
) -> None:
    (workspace / "a.txt").write_text("alpha\n", encoding="utf-8")
    await _read({"paths": ["a.txt"]})

    reply = await _edit(arguments)

    assert (workspace / "a.txt").read_text(encoding="utf-8") == "beta\n"
    assert isinstance(reply, str)
    assert _NOTE not in reply
