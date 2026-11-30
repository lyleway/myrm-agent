"""What a caller hands to a pooled MCP session with its call: the handler it asks for and the context it calls from.

A session is shared by every chat that uses the same server and keeps the context of the chat that started it, so what a
call produces for its caller is delivered in the caller's own context, never the session's.
"""

from __future__ import annotations

import asyncio
import contextvars

import pytest
from langchain_core.runnables.config import RunnableConfig, var_child_runnable_config

from myrm_agent_harness.toolkits.mcp.call_scope import (
    current_oversized_handler,
    in_caller_context,
    oversized_handler_scope,
    serve_call,
)
from myrm_agent_harness.toolkits.mcp.result_processing import OversizedResultHandler

_WHO: contextvars.ContextVar[str] = contextvars.ContextVar("who", default="nobody")


def _handler(owner: str) -> OversizedResultHandler:
    """A handler that reports who owns it and whose context it ran in."""

    def handle(content: str, tool_name: str) -> str | None:
        return f"{owner}:{_WHO.get()}:{tool_name}:{len(content)}"

    return handle


def _context_of(who: str, handler: OversizedResultHandler | None = None) -> contextvars.Context:
    """The context a call carries when it is made by the chat *who*, asking for *handler*."""

    def capture() -> contextvars.Context:
        _WHO.set(who)
        with oversized_handler_scope(handler):
            return contextvars.copy_context()

    return contextvars.Context().run(capture)


class TestOversizedHandlerScope:
    def test_without_a_scope_there_is_no_handler(self) -> None:
        assert current_oversized_handler() is None

    def test_inside_a_scope_the_handler_is_the_one_asked_for(self) -> None:
        with oversized_handler_scope(_handler("chat")):
            handler = current_oversized_handler()

            assert handler is not None
            assert handler("abc", "tool") == "chat:nobody:tool:3"

    def test_the_handler_is_gone_when_the_scope_ends(self) -> None:
        with oversized_handler_scope(_handler("chat")):
            pass

        assert current_oversized_handler() is None

    def test_a_scope_without_a_handler_clears_the_one_of_the_scope_around_it(self) -> None:
        with oversized_handler_scope(_handler("outer")), oversized_handler_scope(None):
            assert current_oversized_handler() is None

    def test_a_scope_ends_even_when_the_block_raises(self) -> None:
        with pytest.raises(RuntimeError, match="boom"), oversized_handler_scope(_handler("chat")):
            raise RuntimeError("boom")

        assert current_oversized_handler() is None

    async def test_a_scope_of_one_task_is_not_seen_by_another(self) -> None:
        inside = asyncio.Event()
        release = asyncio.Event()

        async def holds_a_scope() -> None:
            with oversized_handler_scope(_handler("chat")):
                inside.set()
                await release.wait()

        holder = asyncio.create_task(holds_a_scope())
        await inside.wait()

        assert current_oversized_handler() is None
        release.set()
        await holder


class TestServingACall:
    async def test_a_callback_runs_in_the_context_the_call_came_from(self) -> None:
        async def work() -> tuple[str, str]:
            return _WHO.get(), in_caller_context(_WHO.get)

        _WHO.set("session")

        assert await serve_call(_context_of("chat"), work) == ("session", "chat")

    def test_without_a_call_a_callback_runs_where_it_is(self) -> None:
        _WHO.set("here")

        assert in_caller_context(_WHO.get) == "here"

    async def test_the_arguments_reach_the_work(self) -> None:
        async def work(left: int, *, right: int) -> int:
            return left + right

        assert await serve_call(_context_of("chat"), work, 1, right=2) == 3

    async def test_the_mark_ends_with_the_call(self) -> None:
        async def work() -> str:
            return "done"

        _WHO.set("session")
        await serve_call(_context_of("chat"), work)

        assert in_caller_context(_WHO.get) == "session"

    async def test_the_mark_ends_when_the_work_raises(self) -> None:
        async def work() -> str:
            raise RuntimeError("boom")

        _WHO.set("session")
        with pytest.raises(RuntimeError, match="boom"):
            await serve_call(_context_of("chat"), work)

        assert in_caller_context(_WHO.get) == "session"

    async def test_the_call_starts_without_the_run_config_of_the_session_owner(self) -> None:
        async def work() -> RunnableConfig | None:
            return var_child_runnable_config.get()

        owner_config = RunnableConfig(callbacks=[], tags=["owner"])
        token = var_child_runnable_config.set(owner_config)
        try:
            assert await serve_call(_context_of("chat"), work) is None
            assert var_child_runnable_config.get() is owner_config
        finally:
            var_child_runnable_config.reset(token)

    async def test_the_handler_of_the_caller_runs_in_the_caller_context(self) -> None:
        async def work() -> str | None:
            handler = current_oversized_handler()
            return None if handler is None else handler("abc", "tool")

        _WHO.set("session")

        assert await serve_call(_context_of("chat", _handler("chat")), work) == "chat:chat:tool:3"

    async def test_a_caller_that_asked_for_no_handler_gets_none_even_when_the_session_owner_has_one(self) -> None:
        async def work() -> OversizedResultHandler | None:
            return current_oversized_handler()

        with oversized_handler_scope(_handler("session owner")):
            handler = await serve_call(_context_of("chat"), work)

        assert handler is None

    async def test_two_calls_served_at_once_each_see_their_own_caller(self) -> None:
        both_inside = asyncio.Barrier(2)

        async def work() -> str:
            await both_inside.wait()
            return in_caller_context(_WHO.get)

        first, second = await asyncio.gather(
            asyncio.create_task(serve_call(_context_of("first"), work)),
            asyncio.create_task(serve_call(_context_of("second"), work)),
        )

        assert (first, second) == ("first", "second")
