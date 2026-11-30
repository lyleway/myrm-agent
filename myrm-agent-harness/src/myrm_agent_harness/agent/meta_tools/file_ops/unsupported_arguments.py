"""Tell the model which arguments of a file-tool call had no effect.

[INPUT]
- langchain_core.messages.content::create_text_block (POS: the text block a note becomes in a list reply)
- pydantic::BaseModel, ConfigDict (POS: input models that keep the arguments they do not declare)

[OUTPUT]
- FileToolInput: base of the file tools' input models; keeps undeclared arguments and leaves the published schema as declared
- name_unsupported_arguments: decorator for a file tool's coroutine; an undeclared argument never reaches it and its reply names it
- ToolReply: what a file tool's coroutine returns, a string or a list of content blocks

[POS]
The tool framework drops an argument the input model does not declare, so a call that carries one was served as if it
had not been sent, and the model kept believing it took effect: a check it asked a file tool to run, a read range it
asked for. The input base keeps those arguments long enough for the decorator to name them, in one line after the
reply, together with the arguments the tool does accept. A call without any undeclared argument gets its reply back
untouched, and the schema the model sees does not change.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Awaitable, Callable, Sequence
from typing import ClassVar

from langchain_core.messages.content import create_text_block
from pydantic import BaseModel, ConfigDict
from pydantic.config import JsonDict

type ToolReply = str | Sequence[object]
type ToolCoroutine = Callable[..., Awaitable[ToolReply]]

_MAX_NAMES_SHOWN = 5
_MAX_NAME_CHARS = 40


def _publish_declared_fields_only(schema: JsonDict) -> None:
    """``extra="allow"`` marks the schema open (``additionalProperties``); the model is shown the declared fields alone."""
    schema.pop("additionalProperties", None)


class FileToolInput(BaseModel):
    """Input model of a file tool: it keeps the arguments it does not declare, so the reply can name them."""

    model_config = ConfigDict(extra="allow", json_schema_extra=_publish_declared_fields_only)

    # Spellings the tool's own normalizer reads without declaring them; a call that uses one is not reported.
    alias_names: ClassVar[frozenset[str]] = frozenset()


def _shown(name: str) -> str:
    """A name the model sent, as the note shows it: bounded and printable."""
    return "".join(char if char.isprintable() and not char.isspace() else "?" for char in name[:_MAX_NAME_CHARS])


def _note(tool_name: str, input_model: type[FileToolInput], unsupported: Sequence[str]) -> str:
    names = ", ".join(_shown(name) for name in unsupported[:_MAX_NAMES_SHOWN])
    if len(unsupported) > _MAX_NAMES_SHOWN:
        names += f" and {len(unsupported) - _MAX_NAMES_SHOWN} more"
    subject = (
        f"{names} is not a supported argument" if len(unsupported) == 1 else f"{names} are not supported arguments"
    )
    return f"Note: {subject} and had no effect. {tool_name} accepts: {', '.join(input_model.model_fields)}."


def name_unsupported_arguments(
    tool_name: str, input_model: type[FileToolInput]
) -> Callable[[ToolCoroutine], ToolCoroutine]:
    """Decorate a file tool's coroutine: undeclared arguments are left out of the call and named in its reply.

    A call that fails raises as before; a failure already tells the model what to fix, and nothing was applied.
    """

    def decorate(coroutine: ToolCoroutine) -> ToolCoroutine:
        takes = frozenset(inspect.signature(coroutine).parameters)

        @functools.wraps(coroutine)
        async def run(*args: object, **kwargs: object) -> ToolReply:
            own = {name: value for name, value in kwargs.items() if name in takes}
            unsupported = [name for name in kwargs if name not in takes and name not in input_model.alias_names]
            reply = await coroutine(*args, **own)
            if not unsupported:
                return reply
            note = _note(tool_name, input_model, unsupported)
            return f"{reply}\n\n{note}" if isinstance(reply, str) else [*reply, create_text_block(note)]

        return run

    return decorate


__all__ = ["FileToolInput", "ToolReply", "name_unsupported_arguments"]
