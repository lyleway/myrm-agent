"""What a pooled MCP tool call carries from its caller.

[INPUT]
- result_processing::OversizedResultHandler (POS: the callback a caller asks to persist an oversized result)
- langchain_core.runnables.config::var_child_runnable_config (POS: the run config, callbacks included, a tool call inherits from its context)

[OUTPUT]
- oversized_handler_scope: ask for the handler that serves the oversized results of the calls this task makes
- current_oversized_handler: the handler the call being served was made with
- snapshot_caller_context: the context a call is served in

[POS]
MCP connection pool layer. A pooled session is shared by every chat that uses the same server, and its tasks keep the
context of whoever started it. A call is served in a copy of its caller's context instead, so whatever the serving
reads (the handler of its oversized results, the sink of its UI events, the trace id of its log lines) is the
caller's and nobody else's. Nothing here is configuration of the session: a session holds no per-caller object.
"""

from __future__ import annotations

import contextvars
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from langchain_core.runnables.config import var_child_runnable_config

if TYPE_CHECKING:
    from .result_processing import OversizedResultHandler

_oversized_handler: contextvars.ContextVar[OversizedResultHandler | None] = contextvars.ContextVar(
    "mcp_oversized_handler", default=None
)


@contextmanager
def oversized_handler_scope(handler: OversizedResultHandler | None) -> Iterator[None]:
    """Serve the oversized results of the MCP calls this task makes inside the block with *handler*.

    A call made outside any scope, or inside one with ``None``, has its oversized result truncated: a session never
    falls back to the handler of the caller that created it.
    """
    token = _oversized_handler.set(handler)
    try:
        yield
    finally:
        _oversized_handler.reset(token)


def current_oversized_handler() -> OversizedResultHandler | None:
    """The handler the call being served was made with, ``None`` when its caller asked for none."""
    return _oversized_handler.get()


def snapshot_caller_context() -> contextvars.Context:
    """A copy of the calling task's context for the task that serves its call, without the caller's run config.

    The caller's run already reports the call as one of its tool runs; the callbacks in its run config would hear
    about it a second time from inside the session, so the serving starts without any.
    """
    snapshot = contextvars.copy_context()
    snapshot.run(var_child_runnable_config.set, None)
    return snapshot
