"""PTC RPC server connection rules: what a request costs, and what happens to a call whose client left."""

from __future__ import annotations

import asyncio
import json
import struct
import sys
from collections.abc import AsyncIterator, Callable

import pytest
from langchain_core.tools import BaseTool, StructuredTool

from myrm_agent_harness.toolkits.code_execution.ptc.dispatcher import PtcDispatcher
from myrm_agent_harness.toolkits.code_execution.ptc.models import PtcConfig, PtcRpcRequest
from myrm_agent_harness.toolkits.code_execution.ptc.rpc_server import PtcRpcServer

_BUDGET = 3
_WAIT_SECONDS = 5
_CLEANUP_SECONDS = 0.05


class _SlowTool:
    """A tool that blocks until released and remembers how it ended; its clean-up after a cancellation takes time."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.cancelled = asyncio.Event()
        self.cleaned_up = asyncio.Event()

    def build(self) -> BaseTool:
        async def slow(note: str = "") -> str:
            self.started.set()
            try:
                await self.release.wait()
            except asyncio.CancelledError:
                self.cancelled.set()
                await asyncio.sleep(_CLEANUP_SECONDS)
                self.cleaned_up.set()
                raise
            return f"done {note}"

        return StructuredTool.from_function(coroutine=slow, name="slow", description="Wait until released.")


def _echo_tool() -> BaseTool:
    def echo(text: str) -> str:
        return f"echo {text}"

    return StructuredTool.from_function(func=echo, name="echo", description="Echo the text back.")


@pytest.fixture
def slow() -> _SlowTool:
    return _SlowTool()


@pytest.fixture(
    params=[
        "tcp",
        pytest.param("uds", marks=pytest.mark.skipif(sys.platform == "win32", reason="no unix sockets")),
    ]
)
async def server(request: pytest.FixtureRequest, slow: _SlowTool) -> AsyncIterator[PtcRpcServer]:
    rpc = PtcRpcServer(
        PtcConfig(timeout_seconds=10, max_tool_calls=_BUDGET), PtcDispatcher([slow.build(), _echo_tool()])
    )
    rpc._use_tcp = request.param == "tcp"
    await rpc.start()
    try:
        yield rpc
    finally:
        await asyncio.wait_for(rpc.stop(), timeout=_WAIT_SECONDS)


async def _connect(server: PtcRpcServer) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    if server.tcp_port:
        return await asyncio.open_connection("127.0.0.1", server.tcp_port)
    return await asyncio.open_unix_connection(server.socket_path)


def _frame(tool: str, args: dict[str, object], token: str | None) -> bytes:
    payload = PtcRpcRequest(tool=tool, args=args, auth_token=token).model_dump_json().encode("utf-8")
    return struct.pack("!I", len(payload)) + payload


async def _read_answer(reader: asyncio.StreamReader) -> dict[str, object]:
    header = await asyncio.wait_for(reader.readexactly(4), timeout=_WAIT_SECONDS)
    body = await asyncio.wait_for(reader.readexactly(struct.unpack("!I", header)[0]), timeout=_WAIT_SECONDS)
    answer: dict[str, object] = json.loads(body)
    return answer


async def _ask(server: PtcRpcServer, tool: str, args: dict[str, object], token: str | None) -> dict[str, object]:
    reader, writer = await _connect(server)
    try:
        writer.write(_frame(tool, args, token))
        await writer.drain()
        return await _read_answer(reader)
    finally:
        writer.close()
        await writer.wait_closed()


async def _start_slow_call(server: PtcRpcServer, slow: _SlowTool) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    reader, writer = await _connect(server)
    writer.write(_frame("slow", {"note": "x"}, server.auth_token))
    await writer.drain()
    await asyncio.wait_for(slow.started.wait(), timeout=_WAIT_SECONDS)
    return reader, writer


async def _until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(_WAIT_SECONDS):
        while not condition():
            await asyncio.sleep(0.01)


class TestCallBudget:
    async def test_requests_that_fail_authentication_do_not_spend_the_budget(self, server: PtcRpcServer) -> None:
        wrong, absent = "not-the-token", None
        for token in (wrong, absent, wrong, absent, wrong):
            answer = await _ask(server, "echo", {"text": "x"}, token)
            assert str(answer["error"]).startswith("Unauthorized")
        assert server.call_count == 0

        for index in range(_BUDGET):
            answer = await _ask(server, "echo", {"text": str(index)}, server.auth_token)
            assert answer["result"] == f"echo {index}"

        refused = await _ask(server, "echo", {"text": "over"}, server.auth_token)
        assert "limit reached" in str(refused["error"])
        assert server.call_count == _BUDGET

    async def test_an_unauthenticated_request_over_the_limit_is_still_unauthorized(self, server: PtcRpcServer) -> None:
        for index in range(_BUDGET):
            await _ask(server, "echo", {"text": str(index)}, server.auth_token)

        answer = await _ask(server, "echo", {"text": "x"}, "not-the-token")

        assert str(answer["error"]).startswith("Unauthorized")


class TestClientLeaves:
    @pytest.mark.parametrize("how", ["close", "abort"])
    async def test_a_call_in_flight_is_cancelled_when_the_client_leaves(
        self, server: PtcRpcServer, slow: _SlowTool, how: str
    ) -> None:
        _reader, writer = await _start_slow_call(server, slow)

        if how == "close":
            writer.close()
        else:
            writer.transport.abort()

        await asyncio.wait_for(slow.cancelled.wait(), timeout=_WAIT_SECONDS)
        await _until(lambda: bool(server.dispatcher.records))
        [record] = server.dispatcher.records
        assert (record.tool, record.success, record.error) == ("slow", False, "Cancelled before the tool answered")

    async def test_a_call_the_client_waits_for_is_answered(self, server: PtcRpcServer, slow: _SlowTool) -> None:
        reader, writer = await _start_slow_call(server, slow)

        slow.release.set()
        answer = await _read_answer(reader)
        writer.close()

        assert answer["result"] == "done x"
        assert not slow.cancelled.is_set()
        assert [(record.tool, record.success) for record in server.dispatcher.records] == [("slow", True)]

    async def test_bytes_after_the_request_do_not_cancel_the_call(self, server: PtcRpcServer, slow: _SlowTool) -> None:
        reader, writer = await _start_slow_call(server, slow)

        writer.write(b"stray bytes")
        await writer.drain()
        await asyncio.sleep(0.2)
        assert not slow.cancelled.is_set()

        slow.release.set()
        answer = await _read_answer(reader)
        writer.close()
        assert answer["result"] == "done x"

    async def test_stopping_the_server_returns_after_the_cancelled_call_has_cleaned_up(
        self, server: PtcRpcServer, slow: _SlowTool
    ) -> None:
        _reader, writer = await _start_slow_call(server, slow)

        await asyncio.wait_for(server.stop(), timeout=_WAIT_SECONDS)

        assert slow.cancelled.is_set()
        assert slow.cleaned_up.is_set()
        writer.close()

    async def test_a_client_that_closed_its_write_side_is_gone_and_gets_no_answer(
        self, server: PtcRpcServer, slow: _SlowTool
    ) -> None:
        reader, writer = await _start_slow_call(server, slow)

        writer.write_eof()

        await asyncio.wait_for(slow.cancelled.wait(), timeout=_WAIT_SECONDS)
        with pytest.raises(asyncio.IncompleteReadError):
            await _read_answer(reader)
        writer.close()

    async def test_the_server_keeps_serving_after_a_client_left(self, server: PtcRpcServer, slow: _SlowTool) -> None:
        _reader, writer = await _start_slow_call(server, slow)
        writer.close()
        await asyncio.wait_for(slow.cancelled.wait(), timeout=_WAIT_SECONDS)

        answer = await _ask(server, "echo", {"text": "next"}, server.auth_token)

        assert answer["result"] == "echo next"
        assert server.call_count == 2
