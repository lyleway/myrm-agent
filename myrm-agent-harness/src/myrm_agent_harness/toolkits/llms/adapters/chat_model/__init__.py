"""LangChain chat-model adapter sub-package.

Aggregates the aggregate root (``model``) with its generation mixins and
exception types.

[OUTPUT]
- model: TransportChatModel (LangChain-compatible chat model aggregate root), clean_model_kwargs
- async_mixin / async_stream_mixin / sync_mixin / message_mixin: generation and message assembly mixins
- exceptions: EmptyChoicesError, EmptyStreamError, StreamStallTimeoutError, adapter constants

[POS]
LangChain chat-model adapter layer.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.llms.adapters.chat_model.exceptions import (
        DEVELOPER_ROLE_PATTERN,
        EmptyChoicesError,
        EmptyStreamError,
        StreamStallTimeoutError,
    )
    from myrm_agent_harness.toolkits.llms.adapters.chat_model.model import TransportChatModel, clean_model_kwargs

_EXPORTS: dict[str, tuple[str, str]] = {
    "DEVELOPER_ROLE_PATTERN": ("myrm_agent_harness.toolkits.llms.adapters.chat_model.exceptions", "DEVELOPER_ROLE_PATTERN"),
    "TransportChatModel": ("myrm_agent_harness.toolkits.llms.adapters.chat_model.model", "TransportChatModel"),
    "EmptyChoicesError": ("myrm_agent_harness.toolkits.llms.adapters.chat_model.exceptions", "EmptyChoicesError"),
    "EmptyStreamError": ("myrm_agent_harness.toolkits.llms.adapters.chat_model.exceptions", "EmptyStreamError"),
    "StreamStallTimeoutError": ("myrm_agent_harness.toolkits.llms.adapters.chat_model.exceptions", "StreamStallTimeoutError"),
    "clean_model_kwargs": ("myrm_agent_harness.toolkits.llms.adapters.chat_model.model", "clean_model_kwargs"),
}

__all__ = [
    "DEVELOPER_ROLE_PATTERN",
    "TransportChatModel",
    "EmptyChoicesError",
    "EmptyStreamError",
    "StreamStallTimeoutError",
    "clean_model_kwargs",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
