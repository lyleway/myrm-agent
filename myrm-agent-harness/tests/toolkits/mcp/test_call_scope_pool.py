"""A pooled MCP session serves every chat that connects to the same server; what a call produces goes to its own chat.

The pool shares one session per distinct config, and the session's tasks keep the context of the chat that started it.
Each chat must still get its oversized result persisted by its own handler, in its own context (its workspace, its
artifact queue), and an app view for its own stream. These tests run the production pool, the tool a chat is handed and
the script path against a real loopback server over both HTTP transports, with the chat that started the session
first and the chat under test second.
"""

from __future__ import annotations

import asyncio
import contextvars
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import pytest
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.runnables.config import RunnableConfig, var_child_runnable_config
from langchain_core.tools import BaseTool, StructuredTool
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

from myrm_agent_harness.agent._factory.mcp_routing import _wrap_direct_tool_with_cache
from myrm_agent_harness.agent.skills.mcp.proxy_service import MCPSkillProxyService
from myrm_agent_harness.agent.skills.mcp.skill_set import NO_MCP_SKILLS
from myrm_agent_harness.core.context_vars import chat_id_var
from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from myrm_agent_harness.toolkits.mcp.connection_manager import MCPConnectionManager
from myrm_agent_harness.toolkits.mcp.connection_pool_types import MCPConnection
from myrm_agent_harness.toolkits.mcp.result_processing import OversizedResultHandler
from myrm_agent_harness.toolkits.mcp.session_actor import MCPSessionActor
from myrm_agent_harness.utils.runtime.progress_sink import set_tool_progress_sink
from tests.support.mcp_testkit.gated_pool import Transport
from tests.support.mcp_testkit.live_server import HTTP_ENDPOINT_PATH, start_live_server

_TRANSPORTS: tuple[Transport, ...] = ("streamable_http", "sse")
_SERVER_NAME = "scope"
_BLOB_CHARS = 5000
_TRUNCATION_NOTICE = "Output truncated: showing first 1,000 of"
_APP_RESOURCE = "ui://widget/1"

_CHAT: contextvars.ContextVar[str] = contextvars.ContextVar("chat", default="no chat")


class _Stream:
    """The event stream of one chat."""

    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []

    async def emit(self, event: dict[str, object]) -> None:
        self.events.append(event)


class _Handlings:
    """Which handler persisted a result, for which chat's context."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, str]] = []

    def handler(self, owner: str) -> OversizedResultHandler:
        def handle(content: str, tool_name: str) -> str | None:
            self.seen.append((owner, _CHAT.get()))
            return f"vaulted-by-{owner}"

        return handle


def _build_server() -> MCPServer:
    server = MCPServer("scope-probe")

    @server.tool()
    def blob(size: int) -> str:
        return "x" * size

    @server.tool()
    def view() -> CallToolResult:
        return CallToolResult(
            content=[TextContent(type="text", text="shown")],
            _meta={"ui": {"resourceUri": _APP_RESOURCE}},
        )

    return server


@asynccontextmanager
async def _serve(transport: Transport) -> AsyncIterator[tuple[MCPConnectionManager, str]]:
    """The probe server behind a fresh production pool: the pool and the endpoint URL."""
    server = _build_server()
    live = await start_live_server(server.sse_app() if transport == "sse" else server.streamable_http_app())
    manager = MCPConnectionManager()
    await manager.start()
    try:
        yield manager, f"{live.base_url}{HTTP_ENDPOINT_PATH[transport]}"
    finally:
        await manager.stop()
        await live.stop()


def _config(transport: Transport, url: str, handler: OversizedResultHandler | None = None) -> MCPConfig:
    return MCPConfig(
        name=_SERVER_NAME,
        description="scope probe",
        type=transport,
        url=url,
        connect_timeout=5.0,
        max_output_chars=1000,
        oversized_result_handler=handler,
    )


async def _as_chat[T](who: str, stream: _Stream, work: Callable[[], Awaitable[T]]) -> T:
    """Run *work* as the chat *who*: a task of its own, with its own context and event stream."""

    async def run() -> T:
        _CHAT.set(who)
        chat_id_var.set(f"chat-{who}")
        set_tool_progress_sink(stream)
        return await work()

    return await asyncio.create_task(run())


async def _tool_of(manager: MCPConnectionManager, config: MCPConfig, declared: str) -> tuple[MCPConnection, BaseTool]:
    """Connect as a chat does and take the tool the chat is handed."""
    connection = await manager.get_connection([config])
    [tool] = [tool for tool in connection.tools_by_server[_SERVER_NAME] if tool.name.endswith(f"__{declared}")]
    return connection, _wrap_direct_tool_with_cache(tool, config)


def _text(result: object) -> str:
    return result if isinstance(result, str) else str(result)


@pytest.mark.parametrize("transport", _TRANSPORTS)
class TestOversizedResults:
    async def test_each_chat_gets_its_result_persisted_by_its_own_handler_in_its_own_context(
        self, transport: Transport
    ) -> None:
        async with _serve(transport) as (manager, url):
            handlings = _Handlings()

            async def blob_as(who: str) -> tuple[MCPConnection, str]:
                config = _config(transport, url, handlings.handler(who))
                connection, tool = await _tool_of(manager, config, "blob")
                return connection, _text(await tool.ainvoke({"size": _BLOB_CHARS}))

            first_connection, first = await _as_chat("first", _Stream(), lambda: blob_as("first"))
            second_connection, second = await _as_chat("second", _Stream(), lambda: blob_as("second"))

            assert first_connection is second_connection
            assert "vaulted-by-first" in first
            assert "vaulted-by-second" in second
            assert "vaulted-by-first" not in second
            assert handlings.seen == [("first", "first"), ("second", "second")]

    async def test_a_chat_without_a_handler_is_truncated_not_handled_by_the_chat_that_started_the_session(
        self, transport: Transport
    ) -> None:
        async with _serve(transport) as (manager, url):
            handlings = _Handlings()

            async def blob_as(handler: OversizedResultHandler | None) -> tuple[MCPConnection, str]:
                connection, tool = await _tool_of(manager, _config(transport, url, handler), "blob")
                return connection, _text(await tool.ainvoke({"size": _BLOB_CHARS}))

            first_connection, _ = await _as_chat("first", _Stream(), lambda: blob_as(handlings.handler("first")))
            second_connection, second = await _as_chat("second", _Stream(), lambda: blob_as(None))

            assert first_connection is second_connection
            assert _TRUNCATION_NOTICE in second
            assert "vaulted-by" not in second
            assert handlings.seen == [("first", "first")]

    async def test_a_call_made_outside_any_chat_is_truncated_not_handled_by_the_chat_that_started_the_session(
        self, transport: Transport
    ) -> None:
        async with _serve(transport) as (manager, url):
            handlings = _Handlings()

            async def start_session() -> MCPConnection:
                connection, _ = await _tool_of(manager, _config(transport, url, handlings.handler("first")), "blob")
                return connection

            connection = await _as_chat("first", _Stream(), start_session)
            result = await connection.call(_SERVER_NAME, "blob", {"size": _BLOB_CHARS})

            assert _TRUNCATION_NOTICE in _text(result)
            assert handlings.seen == []

    async def test_a_script_call_uses_the_handler_of_its_own_config(
        self, transport: Transport, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async with _serve(transport) as (manager, url):
            handlings = _Handlings()

            async def pool() -> MCPConnectionManager:
                return manager

            monkeypatch.setattr("myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager", pool)

            async def script_call_as(who: str) -> object:
                config = _config(transport, url, handlings.handler(who))
                service = MCPSkillProxyService(NO_MCP_SKILLS)
                return await service._find_and_invoke([config], _SERVER_NAME, "blob", {"size": _BLOB_CHARS})

            await _as_chat("first", _Stream(), lambda: script_call_as("first"))
            second = await _as_chat("second", _Stream(), lambda: script_call_as("second"))

            assert "vaulted-by-second" in _text(second)
            assert handlings.seen == [("first", "first"), ("second", "second")]


class _Recorder(AsyncCallbackHandler):
    """The callbacks of one chat's run: the tool calls it was told about, with their input."""

    def __init__(self) -> None:
        self.started: list[str] = []

    async def on_tool_start(self, serialized: dict[str, object], input_str: str, **kwargs: object) -> None:
        self.started.append(f"{kwargs.get('name') or serialized.get('name')}:{input_str}")


@pytest.mark.parametrize("transport", _TRANSPORTS)
class TestToolCallEvents:
    async def test_the_run_that_started_the_session_is_not_told_of_the_tool_calls_of_another_chat(
        self, transport: Transport
    ) -> None:
        async with _serve(transport) as (manager, url):
            first_run, second_run = _Recorder(), _Recorder()

            async def start_the_session_inside_a_tool_run() -> None:
                async def connect() -> str:
                    await manager.get_connection([_config(transport, url)])
                    return "connected"

                tool = StructuredTool.from_function(coroutine=connect, name="connect", description="Connect")
                await tool.ainvoke({}, config={"callbacks": [first_run]})

            async def call_as_the_second_chat() -> str:
                _, tool = await _tool_of(manager, _config(transport, url), "blob")
                return _text(await tool.ainvoke({"size": 10}, config={"callbacks": [second_run]}))

            await _as_chat("first", _Stream(), start_the_session_inside_a_tool_run)
            await _as_chat("second", _Stream(), call_as_the_second_chat)

            assert first_run.started == ["connect:{}"]
            assert any("blob" in started for started in second_run.started)


def _record_servings(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, RunnableConfig | None]]:
    """What the serving of each call starts with: the chat it runs for and the run config it holds."""
    servings: list[tuple[str, RunnableConfig | None]] = []
    serve = MCPSessionActor._invoke

    async def recording(actor: MCPSessionActor, tool_name: str, params: dict[str, object]) -> object:
        servings.append((chat_id_var.get(), var_child_runnable_config.get()))
        return await serve(actor, tool_name, params)

    monkeypatch.setattr(MCPSessionActor, "_invoke", recording)
    return servings


@pytest.mark.parametrize("transport", _TRANSPORTS)
class TestServingContext:
    async def test_a_call_is_served_in_the_context_of_its_caller_not_of_the_chat_that_started_the_session(
        self, transport: Transport, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        servings = _record_servings(monkeypatch)
        async with _serve(transport) as (manager, url):

            async def blob() -> str:
                _, tool = await _tool_of(manager, _config(transport, url), "blob")
                return _text(await tool.ainvoke({"size": 10}))

            await _as_chat("first", _Stream(), blob)
            await _as_chat("second", _Stream(), blob)

        assert [chat for chat, _ in servings] == ["chat-first", "chat-second"]

    async def test_a_call_is_served_without_the_run_config_of_its_caller(
        self, transport: Transport, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        servings = _record_servings(monkeypatch)
        async with _serve(transport) as (manager, url):

            async def blob_inside_a_tool_run() -> str:
                _, tool = await _tool_of(manager, _config(transport, url), "blob")
                return _text(await tool.ainvoke({"size": 10}, config={"callbacks": [_Recorder()]}))

            await _as_chat("first", _Stream(), blob_inside_a_tool_run)

        assert [config for _, config in servings] == [None]


@pytest.mark.parametrize("transport", _TRANSPORTS)
class TestAppViews:
    async def test_the_view_of_a_call_goes_to_the_stream_of_the_chat_that_made_it(self, transport: Transport) -> None:
        async with _serve(transport) as (manager, url):
            first_stream, second_stream = _Stream(), _Stream()

            async def view() -> str:
                _, tool = await _tool_of(manager, _config(transport, url), "view")
                return _text(await tool.ainvoke({}))

            await _as_chat("first", first_stream, view)
            first_stream.events.clear()
            await _as_chat("second", second_stream, view)

            assert first_stream.events == []
            [event] = second_stream.events
            mcp_app = event["mcp_app"]
            assert isinstance(mcp_app, dict)
            assert mcp_app["resource_uri"] == _APP_RESOURCE
