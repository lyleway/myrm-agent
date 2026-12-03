"""A session's tools are processed alike at its start and after a refresh, and name the owner of its credentials.

The app views a tool emits name the owner of the session that made the call. The tools a ``list_changed`` refresh
rebinds are a second set the session executes with, so they have to name the same owner as the ones it started with.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.mcp.config import MCPAuthProvider
from myrm_agent_harness.toolkits.mcp.session_actor import MCPSessionActor
from tests.support.mcp_testkit.gated_pool import MutableCredential, OwnedCredential

_PROCESS = "myrm_agent_harness.toolkits.mcp.agent.MCPAgent.process_session_tools"


async def _processed_owners(provider: MCPAuthProvider | None) -> list[str | None]:
    """The owners the session names while processing its tools at start, then after a refresh."""
    actor = MCPSessionActor("srv", {"transport": "stdio"}, auth_provider=provider)
    named: list[str | None] = []

    def process(tools: object, *_: object, **kwargs: str | None) -> object:
        named.append(kwargs["credential_owner"])
        return tools

    session = MagicMock()
    session.list_tools = AsyncMock(return_value=MagicMock(tools=[], next_cursor=None))
    session.call_tool = AsyncMock()

    with patch(_PROCESS, staticmethod(process)):
        actor._apply_tools(object(), [])
        await actor._refresh_tools(session)
    return named


@pytest.mark.parametrize(
    ("provider", "owner"),
    [
        pytest.param(OwnedCredential("alice"), "alice", id="agent-owned credential"),
        pytest.param(MutableCredential("Bearer shared"), None, id="shared credential"),
        pytest.param(None, None, id="no provider"),
    ],
)
async def test_start_and_refresh_name_the_owner_of_the_sessions_credentials(
    provider: MCPAuthProvider | None, owner: str | None
) -> None:
    assert await _processed_owners(provider) == [owner, owner]
