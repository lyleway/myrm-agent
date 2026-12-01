"""The app view of a call names whose connection made it, and its UI resource is read through that connection only.

The pool keeps one session per credential owner, so one server has several sessions at once, each presenting its own
owner's credential. An app view (``tool_end`` with ``mcp_app``) comes from one of them, and the resource it points at has
to be read through the same one: reading through whichever session happens to answer would present another agent's
credential for it. The view carries the owner of the session that produced it; the read names it back. These tests run
the production pool against a real loopback server that serves each owner's credential and refuses every other, over
both HTTP transports.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

from myrm_agent_harness.toolkits.mcp.connection_pool_types import MCPConnection
from myrm_agent_harness.toolkits.mcp.result_processing import emit_mcp_app_event
from myrm_agent_harness.utils.runtime.progress_sink import set_tool_progress_sink
from tests.support.mcp_testkit.gated_pool import (
    GATED_SERVER_NAME,
    GatedPool,
    MutableCredential,
    OwnedCredential,
    Transport,
    serve_gated,
)

_TRANSPORTS: tuple[Transport, ...] = ("streamable_http", "sse")
_APP_RESOURCE = "ui://widget/1"
_WIDGET = b"<p>widget</p>"
_ACCEPTED: set[str | None] = {"Bearer alice", "Bearer bob", "Bearer shared"}


class _Stream:
    """The event stream of one chat."""

    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []

    async def emit(self, event: dict[str, object]) -> None:
        self.events.append(event)


def _build_app_server() -> MCPServer:
    server = MCPServer("app-probe")

    @server.tool()
    def view() -> CallToolResult:
        return CallToolResult(
            content=[TextContent(type="text", text="shown")],
            _meta={"ui": {"resourceUri": _APP_RESOURCE}},
        )

    @server.resource(_APP_RESOURCE)
    def widget() -> str:
        return _WIDGET.decode()

    return server


def _as_agent(served: GatedPool, owner: str) -> GatedPool:
    return served.presenting(OwnedCredential(owner))


def _as_shared(served: GatedPool) -> GatedPool:
    return served.presenting(MutableCredential("Bearer shared"))


async def _view_event(served: GatedPool) -> dict[str, object]:
    """Call the server's app tool as a chat with an event stream of its own, and return the one view event it made."""
    _, view = await served.tool("view")
    stream = _Stream()

    async def run() -> None:
        set_tool_progress_sink(stream)
        await view.ainvoke({})

    await asyncio.create_task(run())
    [event] = stream.events
    mcp_app = event["mcp_app"]
    assert isinstance(mcp_app, dict)
    return mcp_app


async def _connect(served: GatedPool) -> MCPConnection:
    connection, _ = await served.tool("view")
    return connection


async def _read(connection: MCPConnection, **named: str | None) -> bytes:
    return await connection.read_resource(GATED_SERVER_NAME, _APP_RESOURCE, **named)


@pytest.mark.parametrize("transport", _TRANSPORTS)
class TestTheViewNamesTheOwnerOfItsConnection:
    async def test_the_view_of_an_agents_session_names_that_agent(self, transport: Transport) -> None:
        async with serve_gated(transport, accepted=_ACCEPTED, server=_build_app_server()) as served:
            alice_view = await _view_event(_as_agent(served, "alice"))
            bob_view = await _view_event(_as_agent(served, "bob"))

            assert alice_view["credential_owner"] == "alice"
            assert bob_view["credential_owner"] == "bob"
            assert alice_view["resource_uri"] == _APP_RESOURCE

    async def test_the_view_of_a_shared_session_names_no_owner(self, transport: Transport) -> None:
        async with serve_gated(transport, accepted=_ACCEPTED, server=_build_app_server()) as served:
            view = await _view_event(_as_shared(served))

            assert "credential_owner" not in view


@pytest.mark.parametrize("transport", _TRANSPORTS)
class TestTheResourceIsReadThroughTheConnectionOfItsOwner:
    async def test_it_is_read_with_the_credential_of_the_owner_the_view_names(self, transport: Transport) -> None:
        async with serve_gated(transport, accepted=_ACCEPTED, server=_build_app_server()) as served:
            alice, bob = await _connect(_as_agent(served, "alice")), await _connect(_as_agent(served, "bob"))

            before = len(served.gate.presented)
            assert await _read(alice, credential_owner="alice") == _WIDGET
            assert set(served.gate.presented[before:]) == {"Bearer alice"}

            before = len(served.gate.presented)
            assert await _read(bob, credential_owner="bob") == _WIDGET
            assert set(served.gate.presented[before:]) == {"Bearer bob"}

    async def test_it_is_not_read_through_the_connection_of_another_owner(self, transport: Transport) -> None:
        async with serve_gated(transport, accepted=_ACCEPTED, server=_build_app_server()) as served:
            bob = await _connect(_as_agent(served, "bob"))
            before = len(served.gate.presented)

            with pytest.raises(RuntimeError, match="credential owner"):
                await _read(bob, credential_owner="alice")

            assert len(served.gate.presented) == before, "the other owner's session never reached the server"

    async def test_it_is_not_read_through_the_connection_of_an_owner_when_none_is_named(
        self, transport: Transport
    ) -> None:
        async with serve_gated(transport, accepted=_ACCEPTED, server=_build_app_server()) as served:
            alice = await _connect(_as_agent(served, "alice"))
            before = len(served.gate.presented)

            with pytest.raises(RuntimeError, match="credential owner"):
                await _read(alice)

            assert len(served.gate.presented) == before

    async def test_a_shared_connection_is_read_when_no_owner_is_named_and_not_when_one_is(
        self, transport: Transport
    ) -> None:
        async with serve_gated(transport, accepted=_ACCEPTED, server=_build_app_server()) as served:
            shared = await _connect(_as_shared(served))

            assert await _read(shared) == _WIDGET
            with pytest.raises(RuntimeError, match="credential owner"):
                await _read(shared, credential_owner="alice")


class TestTheEventOfAViewCarriesTheOwnerOnlyWhenThereIsOne:
    async def _emit(self, **named: str | None) -> dict[str, object]:
        sink = AsyncMock()
        result = CallToolResult(
            content=[TextContent(type="text", text="shown")], _meta={"ui": {"resourceUri": _APP_RESOURCE}}
        )
        with patch("myrm_agent_harness.utils.runtime.progress_sink.get_tool_progress_sink", return_value=sink):
            await emit_mcp_app_event(result, "mcp__widgets__view", **named)
        event: dict[str, object] = sink.emit.call_args[0][0]
        mcp_app = event["mcp_app"]
        assert isinstance(mcp_app, dict)
        return mcp_app

    async def test_an_owner_is_carried_into_the_event(self) -> None:
        assert (await self._emit(credential_owner="alice"))["credential_owner"] == "alice"

    @pytest.mark.parametrize("named", [{}, {"credential_owner": None}], ids=["not given", "none"])
    async def test_no_owner_is_left_out_of_the_event(self, named: dict[str, str | None]) -> None:
        assert "credential_owner" not in await self._emit(**named)
