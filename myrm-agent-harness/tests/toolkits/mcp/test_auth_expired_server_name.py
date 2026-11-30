"""A lost authorization names the server by the name its owner gave it, whichever way it is found out.

The model calls ``mcp__{identity}__{tool}``, and the identity of a server such as ``天气`` is ``unnamed_…``: nothing a
person recognises. The text the model relays after a refusal and the notice behind the re-authorization toast are for
the user, who knows the server by its configured name. The toast also keys its de-duplication on that name, so a
refusal met by a tool call and one met by the session must name one server alike, and tell the user once.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from langchain_core.tools import StructuredTool
from mcp.shared.exceptions import MCPError

from myrm_agent_harness.toolkits.mcp.agent import MCPAgent
from myrm_agent_harness.toolkits.mcp.errors import MCPToolFailure
from myrm_agent_harness.toolkits.mcp.server_identity import mcp_server_component
from myrm_agent_harness.toolkits.mcp.session_actor import MCPSessionActor

_NOTIFY = "myrm_agent_harness.toolkits.mcp.auth_notify.notify_mcp_auth_expired"
_JSON_RPC_INTERNAL_ERROR = -32603

# Servers whose identity is not their name (a non-ASCII name, a space, a name past the identity bound), and one whose is.
_SERVERS = (
    "天气",
    "Hello World",
    "my-very-long-server-name-for-the-weather-service-v2",
    "weather",
)


def _refused_actor(server: str) -> tuple[MCPSessionActor, str]:
    """A session whose server refuses our credentials, and the model-facing name of its one tool.

    The tool fails the way the MCP SDK reports a ``401`` on a streamable-HTTP request: a generic JSON-RPC error.
    """
    raw = StructuredTool(
        name="get_forecast",
        description="Forecast",
        args_schema={"type": "object", "properties": {"city": {"type": "string"}}},
        coroutine=AsyncMock(
            side_effect=MCPError(code=_JSON_RPC_INTERNAL_ERROR, message="Server returned an error response")
        ),
    )
    [tool] = MCPAgent.process_session_tools([raw], server, None, None, 5.0)
    actor = MCPSessionActor(server, {"transport": "streamable_http"})
    actor._tools = {tool.name: tool}
    actor.auth_state.observe(401)
    return actor, tool.name


class TestAToolCallThatIsRefused:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("server", _SERVERS)
    async def test_the_notice_names_the_server_the_user_gave(self, server: str) -> None:
        actor, tool_name = _refused_actor(server)

        with patch(_NOTIFY) as notify:
            await actor._invoke(tool_name, {"city": "Paris"})

        notify.assert_called_once()
        assert notify.call_args.args[0] == server

    @pytest.mark.asyncio
    @pytest.mark.parametrize("server", _SERVERS)
    async def test_the_text_for_the_model_names_the_server_the_user_gave(self, server: str) -> None:
        actor, tool_name = _refused_actor(server)
        identity = mcp_server_component(server)

        with patch(_NOTIFY):
            result = await actor._invoke(tool_name, {"city": "Paris"})

        assert tool_name.startswith(f"mcp__{identity}__")
        assert isinstance(result, MCPToolFailure)
        assert result.startswith(f"MCP server '{server}' requires re-authorization.")
        if identity != server:
            assert identity not in result


class TestOneRefusalTwoWaysOfFindingOut:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("server", _SERVERS)
    async def test_the_tool_call_and_the_session_tell_the_user_once_under_one_name(self, server: str) -> None:
        actor, tool_name = _refused_actor(server)

        with patch(_NOTIFY) as notify:
            actor._fail_to_start("MCPError: Server returned an error response")
            await actor._invoke(tool_name, {"city": "Paris"})

        assert [call.args[0] for call in notify.call_args_list] == [server]
