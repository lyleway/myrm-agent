"""What shows that an MCP server forgot the session, and what a refused call is told.

The harness cannot tell a forgotten session from any other failure by the words of an error: the MCP SDK words a
body-less ``404`` ``Session terminated`` and passes a JSON-RPC body through untouched, and ``-32602`` is also the answer
to an unknown tool. The status of the HTTP response is the evidence: a ``404`` to a POST that carried the session id.
These tests feed ``SessionLossWatch`` real ``httpx2`` responses and settle real queued calls; the live-server behavior
is in ``test_session_loss_integration.py``.
"""

from __future__ import annotations

import asyncio

import httpx2
import pytest
from mcp import MCPError
from mcp.client.streamable_http import MCP_SESSION_ID
from mcp.types import INVALID_PARAMS, INVALID_REQUEST, METHOD_NOT_FOUND

from myrm_agent_harness.toolkits.mcp.errors import MCPToolFailure
from myrm_agent_harness.toolkits.mcp.session_actor_types import _ResourceRead, _ToolCall
from myrm_agent_harness.toolkits.mcp.session_loss import (
    SessionLossWatch,
    session_expired_failure,
    settle_call_failure,
    settle_read_failure,
)

_SERVER = "linear"
_SESSION = "9f2c"


def _response(status: int, *, method: str = "POST", session: str | None = _SESSION) -> httpx2.Response:
    headers = {MCP_SESSION_ID: session} if session is not None else {}
    return httpx2.Response(status, request=httpx2.Request(method, "https://mcp.example/mcp", headers=headers))


async def _watched(*responses: httpx2.Response) -> SessionLossWatch:
    watch = SessionLossWatch(_SERVER)
    for response in responses:
        await watch.on_response(response)
    return watch


def test_the_header_is_the_one_the_sdk_sends() -> None:
    # The watch keeps its own copy of the name so that the SDK stays unimported until a session is built.
    from myrm_agent_harness.toolkits.mcp import session_loss

    assert session_loss._SESSION_ID_HEADER == MCP_SESSION_ID


class TestWhatShowsThatTheServerForgotTheSession:
    async def test_a_404_to_a_post_that_carried_the_session_id_does(self) -> None:
        watch = await _watched(_response(404))

        assert watch.take_loss(RuntimeError("Session terminated"))

    @pytest.mark.parametrize("status", [400, 401, 403, 405, 500, 503])
    async def test_no_other_status_does(self, status: int) -> None:
        watch = await _watched(_response(status))

        assert not watch.take_loss(RuntimeError("refused"))

    async def test_a_404_to_a_request_without_a_session_id_does_not(self) -> None:
        watch = await _watched(_response(404, session=None))

        assert not watch.take_loss(RuntimeError("Not Found"))

    @pytest.mark.parametrize("method", ["GET", "DELETE"])
    async def test_a_404_to_the_event_stream_or_the_session_end_does_not(self, method: str) -> None:
        watch = await _watched(_response(404, method=method))

        assert not watch.take_loss(RuntimeError("no stream"))

    async def test_a_failure_with_no_refusal_behind_it_is_not_one(self) -> None:
        assert not SessionLossWatch(_SERVER).take_loss(RuntimeError("the tool itself failed"))

    async def test_a_later_success_clears_it(self) -> None:
        watch = await _watched(_response(404), _response(200))

        assert not watch.take_loss(RuntimeError("late"))

    async def test_a_later_status_that_says_nothing_leaves_it(self) -> None:
        watch = await _watched(_response(404), _response(500))

        assert watch.take_loss(RuntimeError("Session terminated"))

    async def test_the_first_failure_that_reads_it_spends_it(self) -> None:
        watch = await _watched(_response(404))

        assert watch.take_loss(RuntimeError("Session terminated"))
        assert not watch.take_loss(RuntimeError("an unrelated failure"))


class TestARefusalThatSaysTheMethodDoesNotExist:
    async def test_is_not_a_lost_session_and_is_spent(self) -> None:
        watch = await _watched(_response(404))

        assert not watch.take_loss(MCPError(METHOD_NOT_FOUND, "Method not found"))
        assert not watch.take_loss(MCPError(INVALID_REQUEST, "Session terminated")), "spent by the first failure"

    @pytest.mark.parametrize("code", [INVALID_REQUEST, INVALID_PARAMS])
    async def test_any_other_error_after_the_refusal_is_a_lost_session(self, code: int) -> None:
        watch = await _watched(_response(404))

        assert watch.take_loss(MCPError(code, "Session not found"))


class TestWhatTheModelIsTold:
    def test_it_names_the_server_and_says_what_to_do(self) -> None:
        text = session_expired_failure(_SERVER)

        assert isinstance(text, MCPToolFailure)
        assert text.startswith(f"MCP server '{_SERVER}' no longer recognizes this session")
        assert "call the tool again" in text

    def test_it_leaves_out_what_only_the_wire_knows(self) -> None:
        text = session_expired_failure(_SERVER).lower()

        assert all(
            word not in text for word in ("404", "http", "session terminated", "session not found", "mcp-session")
        )


class TestTheQueuedCallThatFailed:
    @staticmethod
    def _call() -> _ToolCall:
        return _ToolCall("echo", {}, asyncio.get_running_loop().create_future())

    @staticmethod
    def _read() -> _ResourceRead:
        return _ResourceRead("ui://widget/1", asyncio.get_running_loop().create_future())

    async def test_a_call_refused_for_its_session_gets_the_text_and_asks_for_a_rebuild(self) -> None:
        watch = await _watched(_response(404))
        call = self._call()

        assert settle_call_failure(call, MCPError(INVALID_REQUEST, "Session terminated"), watch)
        assert call.future.result() == session_expired_failure(_SERVER)

    async def test_any_other_call_failure_reaches_the_caller_as_it_is(self) -> None:
        watch = SessionLossWatch(_SERVER)
        call = self._call()
        failure = MCPError(INVALID_PARAMS, "Unknown tool: gone")

        assert not settle_call_failure(call, failure, watch)
        assert call.future.exception() is failure

    async def test_a_resource_read_refused_for_its_session_fails_with_its_own_error_and_asks_for_a_rebuild(
        self,
    ) -> None:
        watch = await _watched(_response(404))
        read = self._read()
        failure = MCPError(INVALID_REQUEST, "Session terminated")

        assert settle_read_failure(read, failure, watch)
        assert read.future.exception() is failure

    async def test_an_answer_the_caller_no_longer_waits_for_is_left_alone(self) -> None:
        watch = await _watched(_response(404))
        call = self._call()
        call.future.cancel()

        assert settle_call_failure(call, MCPError(INVALID_REQUEST, "Session terminated"), watch)
        assert call.future.cancelled()
