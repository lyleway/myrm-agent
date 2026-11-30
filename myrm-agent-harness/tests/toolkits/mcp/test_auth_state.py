"""``MCPAuthState``: a server refuses our credentials exactly when its latest HTTP answer was a ``401``.

The state is fed by the status of every response of the transport, because that is the only evidence the MCP SDK does
not hide: it reports a ``401`` on a request as a generic JSON-RPC error and swallows one on an SSE message post.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import httpx2
import pytest

from myrm_agent_harness.toolkits.mcp.auth_state import MCPAuthState, reauthorization_failure
from myrm_agent_harness.toolkits.mcp.errors import MCPToolFailure

_NOTIFY = "myrm_agent_harness.toolkits.mcp.auth_notify.notify_mcp_auth_expired"


class TestWhatTheStatusSays:
    def test_a_server_starts_out_accepted(self) -> None:
        state = MCPAuthState("srv")

        assert state.required is False
        assert state.detail == ""

    def test_a_401_marks_the_server_and_a_success_clears_it(self) -> None:
        state = MCPAuthState("srv")

        state.observe(401)
        assert state.required is True

        state.observe(200)
        assert state.required is False
        assert state.detail == ""

    @pytest.mark.parametrize("status", [100, 301, 307, 400, 403, 404, 405, 408, 429, 500, 502, 503])
    def test_any_other_status_says_nothing_about_credentials(self, status: int) -> None:
        state = MCPAuthState("srv")

        state.observe(status)
        assert state.required is False

        state.observe(401)
        state.observe(status)
        assert state.required is True, "only a success shows the server accepts the credentials again"

    @pytest.mark.parametrize("status", [200, 201, 202, 204])
    def test_every_success_clears_the_refusal(self, status: int) -> None:
        state = MCPAuthState("srv")
        state.observe(401)

        state.observe(status)

        assert state.required is False

    def test_the_challenge_is_part_of_the_detail_and_is_bounded(self) -> None:
        state = MCPAuthState("srv")

        state.observe(401, 'Bearer realm="mcp", error="invalid_token"')
        assert state.detail == 'HTTP 401 (Bearer realm="mcp", error="invalid_token")'

        state.observe(401, "x" * 10_000)
        assert len(state.detail) < 300

        state.observe(401)
        assert state.detail == "HTTP 401"

    @pytest.mark.asyncio
    async def test_the_response_hook_reads_status_and_challenge_off_the_response(self) -> None:
        state = MCPAuthState("srv")

        await state.on_response(httpx2.Response(401, headers={"WWW-Authenticate": 'Bearer error="invalid_token"'}))
        assert state.required is True
        assert 'Bearer error="invalid_token"' in state.detail

        await state.on_response(httpx2.Response(202))
        assert state.required is False


class TestTellingTheUser:
    def test_a_refusal_is_announced_once(self) -> None:
        state = MCPAuthState("github-mcp")
        state.observe(401, "Bearer")

        with patch(_NOTIFY) as notify:
            assert state.announce() is True
            assert state.announce() is False
            state.observe(401, "Bearer")
            assert state.announce() is False

        notify.assert_called_once_with("github-mcp", "HTTP 401 (Bearer)")

    def test_nothing_is_announced_while_the_server_accepts_us(self) -> None:
        state = MCPAuthState("srv")

        with patch(_NOTIFY) as notify:
            assert state.announce() is False

        notify.assert_not_called()

    @pytest.mark.parametrize("ending", ["success", "reset"])
    def test_the_next_loss_after_a_recovery_is_announced_again(self, ending: str) -> None:
        state = MCPAuthState("srv")
        with patch(_NOTIFY) as notify:
            state.observe(401)
            state.announce()

            if ending == "success":
                state.observe(200)
            else:
                state.reset()
            state.observe(401)
            assert state.announce() is True

        assert notify.call_count == 2


class TestAFailedCall:
    @pytest.mark.asyncio
    async def test_a_failure_while_the_server_refuses_us_is_reported_as_a_lost_authorization(self) -> None:
        state = MCPAuthState("srv")
        state.observe(401)

        with patch(_NOTIFY) as notify:
            result = await state.guard_call(AsyncMock(side_effect=RuntimeError("Server returned an error response"))())

        assert isinstance(result, MCPToolFailure)
        assert result == reauthorization_failure("srv")
        notify.assert_called_once()

    @pytest.mark.asyncio
    async def test_a_failure_text_is_reported_as_a_lost_authorization_too(self) -> None:
        state = MCPAuthState("srv")
        state.observe(401)

        with patch(_NOTIFY):
            result = await state.guard_call(AsyncMock(return_value=MCPToolFailure("timed out"))())

        assert result == reauthorization_failure("srv")

    @pytest.mark.asyncio
    async def test_a_failure_stays_what_it_is_while_the_server_accepts_us(self) -> None:
        state = MCPAuthState("srv")

        with patch(_NOTIFY) as notify, pytest.raises(RuntimeError, match="boom"):
            await state.guard_call(AsyncMock(side_effect=RuntimeError("boom"))())

        notify.assert_not_called()
        assert await state.guard_call(AsyncMock(return_value=MCPToolFailure("timed out"))()) == "timed out"

    @pytest.mark.asyncio
    async def test_a_result_is_never_replaced_by_a_refusal_that_came_after_it(self) -> None:
        state = MCPAuthState("srv")
        state.observe(401)

        with patch(_NOTIFY) as notify:
            assert await state.guard_call(AsyncMock(return_value="fine")()) == "fine"

        notify.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_cancelled_call_stays_cancelled(self) -> None:
        state = MCPAuthState("srv")
        state.observe(401)

        with patch(_NOTIFY) as notify, pytest.raises(asyncio.CancelledError):
            await state.guard_call(AsyncMock(side_effect=asyncio.CancelledError())())

        notify.assert_not_called()


def test_the_text_for_the_model_names_the_server_and_what_to_do() -> None:
    text = reauthorization_failure("天气")

    assert isinstance(text, MCPToolFailure)
    assert text.startswith("MCP server '天气' requires re-authorization.")
    assert "Ask the user to re-authorize" in text
