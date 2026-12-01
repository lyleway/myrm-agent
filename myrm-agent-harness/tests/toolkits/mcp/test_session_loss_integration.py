"""A server that forgot the session is found out from its first refusal, and only from that.

A streamable-HTTP server forgets its sessions when it restarts, is redeployed or leaves one idle too long, and answers
``404`` to a request that carries the forgotten session id. The MCP SDK keeps that id and never initializes again, so
every later call failed until the idle probe, 180 seconds after the last call, found the session dead. These tests run
the production pool and actor against a real loopback server that forgets its sessions on command, in the two ways
servers answer (a body-less ``404``, and the JSON-RPC body the SDK's own server sends), and check that the first refused
call is told what happened, that the next one works on a rebuilt session, and that the refusals which are not a lost
session leave the session alone.
"""

from __future__ import annotations

import asyncio

import pytest
from mcp import MCPError
from mcp.types import INVALID_PARAMS, METHOD_NOT_FOUND

from myrm_agent_harness.toolkits.mcp import session_actor
from myrm_agent_harness.toolkits.mcp.errors import MCPToolFailure
from myrm_agent_harness.toolkits.mcp.session_actor import _KEEPALIVE_INTERVAL, _RECONNECT_MAX_ATTEMPTS
from tests.support.mcp_testkit.gated_pool import GATED_SERVER_NAME
from tests.support.mcp_testkit.live_server import build_probe_mcp_server
from tests.support.mcp_testkit.session_gate import SESSION_NOT_FOUND, Answer, SessionGate, serve_forgetful

_SERVER = GATED_SERVER_NAME
_NOTICE = f"MCP server '{_SERVER}' no longer recognizes this session"
_RESOURCE = "ui://widget/1"
_WIDGET = "<p>widget</p>"
# A rebuild takes about a second; the idle probe it replaces waits `_KEEPALIVE_INTERVAL` (180 s).
_REBUILD_BUDGET_S = 15.0

_NO_BODY = pytest.param(Answer(404), id="404 without a body")
_JSON_RPC_BODY = pytest.param(Answer(404, SESSION_NOT_FOUND), id="404 with the SDK server's JSON-RPC body")


def _text(result: object) -> str:
    return result if isinstance(result, str) else str(result)


def _statuses(gate: SessionGate, rpc_method: str) -> list[int]:
    return [seen.status for seen in gate.requests if seen.rpc_method == rpc_method]


class TestAServerThatForgetsTheSession:
    @pytest.mark.parametrize("forgotten", [_NO_BODY, _JSON_RPC_BODY])
    async def test_the_first_refused_call_is_told_and_the_next_one_works_on_a_rebuilt_session(
        self, forgotten: Answer
    ) -> None:
        async with serve_forgetful() as served:
            _, echo = await served.echo()
            assert "echo:before" in _text(await echo.ainvoke({"text": "before"}))

            served.gate.forget(forgotten)
            refused = await echo.ainvoke({"text": "refused"})
            again = await asyncio.wait_for(echo.ainvoke({"text": "again"}), _REBUILD_BUDGET_S)

            assert isinstance(refused, MCPToolFailure)
            assert refused.startswith(_NOTICE)
            assert "echo:again" in _text(again)
            assert served.gate.initializations == 2, "one extra initialize, no more"
            assert len(set(served.gate.sessions)) == 2, "the rebuilt session has an id of its own"
            assert _statuses(served.gate, "tools/call") == [200, 404, 200], "the refused call was not sent again"

    async def test_the_rebuild_does_not_wait_for_the_idle_probe(self) -> None:
        assert _KEEPALIVE_INTERVAL == 180.0
        async with serve_forgetful() as served:
            _, echo = await served.echo()
            served.gate.forget(Answer(404, SESSION_NOT_FOUND))

            await echo.ainvoke({"text": "refused"})
            began = asyncio.get_running_loop().time()
            assert "echo:soon" in _text(await asyncio.wait_for(echo.ainvoke({"text": "soon"}), _REBUILD_BUDGET_S))

            assert asyncio.get_running_loop().time() - began < _REBUILD_BUDGET_S < _KEEPALIVE_INTERVAL

    async def test_a_session_forgotten_again_is_rebuilt_again(self) -> None:
        async with serve_forgetful() as served:
            _, echo = await served.echo()

            for round_ in ("first", "second"):
                served.gate.forget(Answer(404, SESSION_NOT_FOUND))
                assert isinstance(await echo.ainvoke({"text": f"{round_} refused"}), MCPToolFailure)
                assert f"echo:{round_}" in _text(
                    await asyncio.wait_for(echo.ainvoke({"text": round_}), _REBUILD_BUDGET_S)
                )

            assert served.gate.initializations == 3
            assert len(set(served.gate.sessions)) == 3

    async def test_a_resource_read_the_server_refuses_rebuilds_the_session_too(self) -> None:
        server = build_probe_mcp_server()

        @server.resource(_RESOURCE)
        def widget() -> str:
            return _WIDGET

        async with serve_forgetful(server=server) as served:
            connection, echo = await served.echo()
            assert await connection.read_resource(_SERVER, _RESOURCE) == _WIDGET.encode()

            served.gate.forget(Answer(404, SESSION_NOT_FOUND))
            with pytest.raises(MCPError):
                await connection.read_resource(_SERVER, _RESOURCE)

            assert "echo:next" in _text(await asyncio.wait_for(echo.ainvoke({"text": "next"}), _REBUILD_BUDGET_S))
            assert served.gate.initializations == 2


class TestARefusalThatIsNotALostSession:
    @pytest.mark.parametrize("refusal", [_NO_BODY, _JSON_RPC_BODY])
    async def test_a_404_for_a_request_without_a_session_id_leaves_the_session_alone(self, refusal: Answer) -> None:
        async with serve_forgetful(stateless=True) as served:
            _, echo = await served.echo()
            assert served.gate.sessions == [], "a stateless server issues no session id"

            served.gate.answer_all(refusal, rpc_method="tools/call")
            with pytest.raises(MCPError):
                await echo.ainvoke({"text": "refused"})

            served.gate.pass_through()
            assert "echo:next" in _text(await echo.ainvoke({"text": "next"}))
            assert served.gate.initializations == 1

    async def test_a_404_that_says_the_method_does_not_exist_leaves_the_session_alone(self) -> None:
        async with serve_forgetful() as served:
            _, echo = await served.echo()
            [session] = served.gate.sessions

            served.gate.answer_all(Answer(404, (METHOD_NOT_FOUND, "Method not found")), rpc_method="tools/call")
            with pytest.raises(MCPError) as refused:
                await echo.ainvoke({"text": "refused"})

            served.gate.pass_through()
            assert "echo:next" in _text(await echo.ainvoke({"text": "next"}))
            assert refused.value.code == METHOD_NOT_FOUND
            assert served.gate.initializations == 1
            assert served.gate.sessions == [session]

    async def test_an_unknown_tool_leaves_the_session_alone_however_often_it_is_called(self) -> None:
        async with serve_forgetful() as served:
            _, echo = await served.echo()
            [session] = served.gate.sessions

            served.gate.answer_all(Answer(200, (INVALID_PARAMS, "Unknown tool: gone")), rpc_method="tools/call")
            for _ in range(3):
                with pytest.raises(MCPError) as refused:
                    await echo.ainvoke({"text": "gone"})
                assert refused.value.code == INVALID_PARAMS

            served.gate.pass_through()
            assert "echo:next" in _text(await echo.ainvoke({"text": "next"}))
            assert served.gate.initializations == 1
            assert served.gate.sessions == [session]

    async def test_a_server_that_no_longer_answers_this_protocol_version_leaves_the_session_alone(self) -> None:
        async with serve_forgetful() as served:
            _, echo = await served.echo()

            served.gate.answer_all(
                Answer(400, (INVALID_PARAMS, "Unsupported protocol version")), rpc_method="tools/call"
            )
            with pytest.raises(MCPError) as refused:
                await echo.ainvoke({"text": "refused"})

            assert refused.value.code == INVALID_PARAMS
            assert served.gate.initializations == 1

    async def test_a_server_that_refuses_everything_is_rebuilt_within_the_budget_and_then_given_up(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(session_actor, "_RECONNECT_BACKOFF_BASE", 0.0)
        async with serve_forgetful() as served:
            _, echo = await served.echo()

            served.gate.answer_all(Answer(404))
            assert isinstance(await echo.ainvoke({"text": "refused"}), MCPToolFailure)
            with pytest.raises(RuntimeError, match="reconnect exhausted"):
                await asyncio.wait_for(echo.ainvoke({"text": "queued"}), _REBUILD_BUDGET_S)

            assert served.gate.initializations == 1 + _RECONNECT_MAX_ATTEMPTS
