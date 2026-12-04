"""Hand a duck-typed test double or a JSON payload to code that is annotated for something stricter.

[INPUT]
- (stdlib: collections.abc, typing)
- langchain_core: BaseChatModel, BaseTool, StructuredTool

[OUTPUT]
- as_chat_model(double): the double, typed as the chat model an agent or manager is annotated to take
- coroutine_of(tool): the async entry point of a delegate tool, which is a ``StructuredTool`` at run time and typed
  ``BaseTool`` by the factory; its payload is JSON whose shape each test asserts for itself
- as_mutable(view): a read-only view typed as writable, for the test that writes to it to show that it refuses
- at(payload, *path): the value under a path of keys and indexes in a payload typed ``object``
- items_at(payload, *path): the same, asserted to be a list

[POS]
Shared by the sub-agent tests that drive production code with small fakes (a scripted model, a catalog stub) and read
the JSON payloads it returns. The cast sits in one named helper instead of a ``type: ignore`` on every call, and
``coroutine_of`` fails with the tool's name when the tool has no async entry point, where a bare ``tool.coroutine(...)``
would fail with ``NoneType`` not callable.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, MutableMapping
from typing import cast

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.tools import BaseTool, StructuredTool


def as_chat_model(double: object) -> BaseChatModel:
    return cast("BaseChatModel", double)


def coroutine_of(tool: BaseTool) -> Callable[..., Awaitable[dict[str, object]]]:
    assert isinstance(tool, StructuredTool) and tool.coroutine is not None, f"{tool.name} has no async entry point"
    return tool.coroutine


def as_mutable[K](view: Mapping[K, object]) -> MutableMapping[K, object]:
    return cast("MutableMapping[K, object]", view)


def at(payload: object, *path: str | int) -> object:
    value = payload
    for step in path:
        value = cast("Mapping[str | int, object]", value)[step]
    return value


def items_at(payload: object, *path: str | int) -> list[object]:
    items = at(payload, *path)
    assert isinstance(items, list), f"{path} is a {type(items).__name__}, not a list"
    return items
