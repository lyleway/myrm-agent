"""Integration: a connector's send reaches the approval gate under the name the model sees.

Each listed connector tool is renamed the way the assembly renames it (``mcp_tool_name``) and goes through the real
``evaluate_tool_batch`` after the server's own registration. With auto mode on and a security reviewer that always answers
ALLOW, and with YOLO on, the send waits for a person, the reviewer is never asked, and the card hides "always allow".
A tool of the same connector that is not on the list is released by both: the list, not the connector, decides what waits.
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import myrm_agent_harness.agent.security.approval_flow as approval_flow
import pytest
from langchain_core.messages import ToolCall
from myrm_agent_harness.agent.middlewares.approval._allow_always import should_block_allow_always
from myrm_agent_harness.agent.middlewares.approval.batch_processor import evaluate_tool_batch
from myrm_agent_harness.agent.middlewares.approval.helpers import reset_denial_counter
from myrm_agent_harness.agent.security.types import ReviewDecision, ReviewResult, SecurityConfig
from myrm_agent_harness.toolkits.mcp.config import mcp_tool_name

from app.core.security.third_party_visible_tools import CONNECTOR_SEND_TOOLS, register_server_third_party_visible_tools

_REVIEWER = "myrm_agent_harness.agent.middlewares.approval._batch_review._security_reviewer"

# One tool per connector that only reads; the package publishes it and the list does not carry it.
_READS = (("qq-mail", "get_recent_emails"), ("lark-mcp", "im.v1.message.list"), ("dingtalk-mcp", "searchUser"))
_SENDS = [(server, tool) for server, tools in CONNECTOR_SEND_TOOLS.items() for tool in tools]

_AUTO_MODE = SecurityConfig(auto_mode_enabled=True)
_YOLO_MODE = SecurityConfig(yolo_mode_enabled=True)
_MODES = pytest.mark.parametrize("config", [_AUTO_MODE, _YOLO_MODE], ids=["auto-mode", "yolo"])


@pytest.fixture(autouse=True)
def _server_registration() -> Iterator[None]:
    register_server_third_party_visible_tools()
    approval_flow._allowlist = approval_flow.Allowlist()
    reset_denial_counter()
    yield


def _call(server: str, tool: str) -> ToolCall:
    return ToolCall(type="tool_call", name=mcp_tool_name(server, tool), args={"message": "hello"}, id="tc_connector")


def _reviewer_that_allows() -> AsyncMock:
    reviewer = AsyncMock()
    reviewer.review = AsyncMock(return_value=ReviewResult(decision=ReviewDecision.ALLOW, reason="stub allows"))
    return reviewer


@_MODES
@pytest.mark.parametrize(("server", "tool"), _SENDS, ids=[f"{server}/{tool}" for server, tool in _SENDS])
async def test_a_listed_send_waits_for_a_person_and_hides_always_allow(config: SecurityConfig, server: str, tool: str) -> None:
    reviewer = _reviewer_that_allows()
    call = _call(server, tool)

    with patch(_REVIEWER, reviewer):
        approved, denied, pending = await evaluate_tool_batch(
            [call], config, is_cron=False, workspace_root="/tmp", session_key="s-send", args_hashes={}, is_interactive=True
        )

    assert (approved, denied) == ([], [])
    assert len(pending) == 1
    extra_ctx = pending[0][4]
    assert extra_ctx is not None
    assert extra_ctx.get("socially_irreversible") is True
    assert extra_ctx.get("hide_allow_always") is True
    assert should_block_allow_always(call, extra_ctx) is True
    reviewer.review.assert_not_awaited()


@_MODES
@pytest.mark.parametrize(("server", "tool"), _READS, ids=[f"{server}/{tool}" for server, tool in _READS])
async def test_a_tool_of_the_same_connector_off_the_list_is_released(config: SecurityConfig, server: str, tool: str) -> None:
    reviewer = _reviewer_that_allows()

    with patch(_REVIEWER, reviewer):
        approved, denied, pending = await evaluate_tool_batch(
            [_call(server, tool)],
            config,
            is_cron=False,
            workspace_root="/tmp",
            session_key="s-read",
            args_hashes={},
            is_interactive=True,
        )

    assert (len(approved), denied, pending) == (1, [], [])
