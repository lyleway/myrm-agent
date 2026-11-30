"""What a caller hands to a pooled MCP session with its call: the handler it asks for and the context it calls from.

A session is shared by every chat that uses the same server and keeps the context of the chat that started it, so a call
is served in a copy of its caller's context, never in the session's.
"""

from __future__ import annotations

import asyncio
import contextvars

import pytest
from langchain_core.runnables.config import RunnableConfig, var_child_runnable_config

from myrm_agent_harness.toolkits.mcp.call_scope import (
    current_oversized_handler,
    oversized_handler_scope,
    snapshot_caller_context,
)
from myrm_agent_harness.toolkits.mcp.result_processing import OversizedResultHandler

_WHO: contextvars.ContextVar[str] = contextvars.ContextVar("who", default="nobody")


def _handler(owner: str) -> OversizedResultHandler:
    """A handler that reports who owns it and whose context it ran in."""

    def handle(content: str, tool_name: str) -> str | None:
        return f"{owner}:{_WHO.get()}:{tool_name}:{len(content)}"

    return handle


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


class TestCallerContextSnapshot:
    async def test_the_snapshot_holds_what_the_calling_task_holds(self) -> None:
        _WHO.set("chat")

        assert snapshot_caller_context().run(_WHO.get) == "chat"

    async def test_what_the_caller_does_afterwards_does_not_reach_the_snapshot(self) -> None:
        _WHO.set("chat")
        snapshot = snapshot_caller_context()

        _WHO.set("later")

        assert snapshot.run(_WHO.get) == "chat"

    async def test_what_the_serving_sets_does_not_reach_the_caller(self) -> None:
        _WHO.set("chat")
        snapshot = snapshot_caller_context()

        snapshot.run(_WHO.set, "serving")

        assert _WHO.get() == "chat"

    async def test_the_handler_of_the_caller_is_in_the_snapshot(self) -> None:
        handler = _handler("chat")

        with oversized_handler_scope(handler):
            snapshot = snapshot_caller_context()

        assert snapshot.run(current_oversized_handler) is handler

    async def test_the_snapshot_has_no_run_config_and_the_caller_keeps_its_own(self) -> None:
        config = RunnableConfig(callbacks=[], tags=["chat"])
        token = var_child_runnable_config.set(config)
        try:
            snapshot = snapshot_caller_context()

            assert snapshot.run(var_child_runnable_config.get) is None
            assert var_child_runnable_config.get() is config
        finally:
            var_child_runnable_config.reset(token)
