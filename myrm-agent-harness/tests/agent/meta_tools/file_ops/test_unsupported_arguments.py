"""The reply of a file tool names the arguments it did not take, and says nothing when it took every one.

The tool framework drops an argument the input model does not declare. Without the note, a call that carried one was
served as if it had not, and the model went on believing it had taken effect.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import ClassVar

import pytest
from langchain_core.messages.content import create_text_block
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool

from myrm_agent_harness.agent.meta_tools.file_ops.file_edit_tool import FileEditInput, create_file_edit_tool
from myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool import FileReadInput, create_file_read_tool
from myrm_agent_harness.agent.meta_tools.file_ops.file_write_tool import FileWriteInput, create_file_write_tool
from myrm_agent_harness.agent.meta_tools.file_ops.unsupported_arguments import (
    FileToolInput,
    ToolReply,
    name_unsupported_arguments,
)


class _ExampleInput(FileToolInput):
    alias_names: ClassVar[frozenset[str]] = frozenset({"file_path"})

    path: str
    mode: str = "all"


class _Calls:
    """Records what reached the decorated function, and replies with a fixed reply."""

    def __init__(self, reply: ToolReply) -> None:
        self.reply = reply
        self.seen: list[dict[str, object]] = []
        self.tool = name_unsupported_arguments("example_tool", _ExampleInput)(self._function)

    async def _function(self, path: str, mode: str = "all", *, config: object) -> ToolReply:
        self.seen.append({"path": path, "mode": mode, "config": config})
        return self.reply


async def test_a_call_with_only_declared_arguments_gets_its_reply_back_untouched() -> None:
    text = _Calls("done")
    blocks = _Calls([create_text_block("body")])

    assert await text.tool(path="a", mode="stream", config="cfg") == "done"
    assert await blocks.tool(path="a", config="cfg") is blocks.reply


async def test_an_undeclared_argument_is_named_after_the_reply_and_never_reaches_the_function() -> None:
    calls = _Calls("done")

    reply = await calls.tool(path="a", verify_command="make test", config="cfg")

    assert reply == (
        "done\n\nNote: verify_command is not a supported argument and had no effect. example_tool accepts: path, mode."
    )
    assert calls.seen == [{"path": "a", "mode": "all", "config": "cfg"}]


async def test_several_undeclared_arguments_are_named_in_the_order_they_were_sent() -> None:
    calls = _Calls("done")

    reply = await calls.tool(path="a", timeout=5, offset=1, config="cfg")

    assert isinstance(reply, str)
    assert reply.endswith(
        "Note: timeout, offset are not supported arguments and had no effect. example_tool accepts: path, mode."
    )


async def test_a_spelling_the_tool_reads_anyway_is_not_reported() -> None:
    calls = _Calls("done")

    assert await calls.tool(path="a", file_path="a", config="cfg") == "done"
    assert calls.seen == [{"path": "a", "mode": "all", "config": "cfg"}]


async def test_a_list_reply_gets_the_note_as_one_more_text_block() -> None:
    body = create_text_block("body")
    calls = _Calls([body])

    reply = await calls.tool(path="a", offset=1, config="cfg")

    assert not isinstance(reply, str)
    assert reply[0] is body
    assert len(reply) == 2
    note = reply[1]
    assert isinstance(note, dict)
    assert note["type"] == "text"
    assert note["text"] == (
        "Note: offset is not a supported argument and had no effect. example_tool accepts: path, mode."
    )


async def test_a_long_list_of_names_is_cut_after_five() -> None:
    calls = _Calls("done")

    reply = await calls.tool(path="a", config="cfg", **{f"arg{index}": index for index in range(8)})

    assert isinstance(reply, str)
    assert "Note: arg0, arg1, arg2, arg3, arg4 and 3 more are not supported arguments and had no effect." in reply


@pytest.mark.parametrize(
    ("sent", "shown"),
    [
        ("x" * 100, "x" * 40),
        ("two words", "two?words"),
        ("line\nbreak", "line?break"),
        ("nul\x00byte", "nul?byte"),
    ],
)
async def test_a_name_is_shown_bounded_and_printable(sent: str, shown: str) -> None:
    calls = _Calls("done")

    reply = await calls.tool(path="a", config="cfg", **{sent: 1})

    assert isinstance(reply, str)
    assert f"Note: {shown} is not a supported argument" in reply


async def test_a_failing_call_raises_as_before_and_names_nothing() -> None:
    @name_unsupported_arguments("example_tool", _ExampleInput)
    async def failing(path: str, *, config: object) -> ToolReply:
        raise ValueError(f"cannot serve {path}")

    with pytest.raises(ValueError, match="cannot serve a"):
        await failing(path="a", verify_command="make test", config="cfg")


_FILE_TOOLS: list[tuple[Callable[[], BaseTool], type[FileToolInput]]] = [
    (create_file_read_tool, FileReadInput),
    (create_file_edit_tool, FileEditInput),
    (create_file_write_tool, FileWriteInput),
]


@pytest.mark.parametrize(("factory", "input_model"), _FILE_TOOLS)
def test_a_file_tool_publishes_exactly_the_fields_it_declares(
    factory: Callable[[], BaseTool], input_model: type[FileToolInput]
) -> None:
    """Keeping undeclared arguments must not show up in what the model is sent: an open object invites extra arguments."""
    parameters = convert_to_openai_tool(factory())["function"]["parameters"]

    assert set(parameters["properties"]) == set(input_model.model_fields)
    assert "additionalProperties" not in parameters
    assert "additionalProperties" not in input_model.model_json_schema()
