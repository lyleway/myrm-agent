"""The caller's side of a pooled MCP tool call.

[INPUT]
- result_processing::OversizedResultHandler (POS: the callback a caller asks to persist an oversized result)
- langchain_core.runnables.config::var_child_runnable_config (POS: the run config, callbacks included, a tool call inherits from its context)

[OUTPUT]
- oversized_handler_scope: ask for the handler that serves the oversized results of the calls this task makes
- serve_call: run the serving of a call in the session's task, remembering the context the call came from and starting it without the run config of the session's creator
- in_caller_context: run a callback in the context the call being served came from
- current_oversized_handler: the handler the caller of the call being served asked for, set to run in that context

[POS]
MCP connection pool layer. A pooled session is shared by every chat that uses the same server, and its tasks keep the
context of whoever started it. What a call produces for its own caller (a vaulted result, an inline artifact, a UI
event) must reach that caller and nobody else, and what the call is must not reach whoever started the session (the
callbacks of that run), so the caller's context travels with the call, these callbacks run in it, and the call
starts without the creator's run config. Nothing here is configuration of the session: a session holds no per-caller
object.
"""

from __future__ import annotations

import contextvars
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from langchain_core.runnables.config import var_child_runnable_config

if TYPE_CHECKING:
    from .result_processing import OversizedResultHandler

_oversized_handler: contextvars.ContextVar[OversizedResultHandler | None] = contextvars.ContextVar(
    "mcp_oversized_handler", default=None
)
_serving: contextvars.ContextVar[contextvars.Context | None] = contextvars.ContextVar(
    "mcp_serving_call_context", default=None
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


async def serve_call[**P, T](
    caller: contextvars.Context | None, fn: Callable[P, Awaitable[T]], *args: P.args, **kwargs: P.kwargs
) -> T:
    """Await ``fn(*args, **kwargs)`` as the serving of a call that came from the *caller* context.

    The session's task inherited the LangChain run config (its callbacks) of the run that started the session; a call
    served for another chat must not report its tool input to those callbacks, so the call starts without any.
    Run it as its own task: both settings live in that task's context and never reach the session's next call.
    """
    serving = _serving.set(caller)
    run_config = var_child_runnable_config.set(None)
    try:
        return await fn(*args, **kwargs)
    finally:
        var_child_runnable_config.reset(run_config)
        _serving.reset(serving)


def in_caller_context[**P, T](fn: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    """Run *fn* in the context of the call being served, or right here when no call is being served."""
    caller = _serving.get()
    if caller is None:
        return fn(*args, **kwargs)
    return caller.run(fn, *args, **kwargs)


def current_oversized_handler() -> OversizedResultHandler | None:
    """The handler the caller of the call being served asked for, bound to run in that caller's context."""
    handler = in_caller_context(_oversized_handler.get)
    if handler is None:
        return None
    return lambda content, tool_name: in_caller_context(handler, content, tool_name)
