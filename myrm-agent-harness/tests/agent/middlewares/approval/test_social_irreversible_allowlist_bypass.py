"""Regression: socially irreversible actions (git push, registered outbound tools) cannot bypass approval via allowlist.

This module depends on the three server-owned outbound names classifying via the business-layer
registration (channel_notify, channel_notify_tool, artifact_publish), so an autouse fixture
registers them here and clears the registry again on teardown.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from langchain_core.messages import AIMessage, ToolCall

from myrm_agent_harness.agent.middlewares.approval import (
    ToolApprovalMiddleware,
    set_approval_user_id,
)
from myrm_agent_harness.core.security.tool_registry import (
    register_third_party_visible_tools,
    reset_third_party_visible_registry,
)


class MockRuntime:
    pass


@pytest.fixture(autouse=True)
def _registered_outbound_names() -> Iterator[None]:
    """Register this module's server-owned outbound names; clear the registry again on teardown."""
    register_third_party_visible_tools(("channel_notify", "channel_notify_tool", "artifact_publish"))
    yield
    reset_third_party_visible_registry()


@pytest.fixture(autouse=True)
def _isolation() -> None:
    """Fresh allowlist so leftover entries from other test modules cannot leak in."""
    import myrm_agent_harness.agent.security.approval_flow as approval_flow

    approval_flow._allowlist = approval_flow.Allowlist()


@pytest.mark.asyncio
async def test_irreversible_social_action_blocks_allowlist_bypass(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that git push and channel notifications cannot bypass approval via allowlist."""
    from myrm_agent_harness.agent.security.approval_flow import AllowlistEntry, get_allowlist

    user_id = "test_user_irreversible"
    set_approval_user_id(user_id)
    allowlist = get_allowlist()
    await allowlist.load_user(user_id)
    # Add a broad allow entry for shell_exec and channel_notify
    await allowlist.add(user_id, AllowlistEntry(permission="shell_exec", tool_name="shell_exec"))
    await allowlist.add(user_id, AllowlistEntry(permission="channel_notify", tool_name="channel_notify"))

    middleware = ToolApprovalMiddleware()

    interrupt_calls = []

    def mock_interrupt(payload):
        interrupt_calls.append(payload)
        return {"decisions": [{"type": "deny", "allow_always": False}]}

    monkeypatch.setattr(
        "myrm_agent_harness.agent.middlewares.approval.middleware.interrupt",
        mock_interrupt,
    )

    # 1. git push tool call
    state_git = {
        "messages": [
            AIMessage(
                content="Pushing code.",
                tool_calls=[
                    ToolCall(
                        type="tool_call",
                        name="shell_exec",
                        args={"command": "git push origin main --force"},
                        id="call_git_push",
                    ),
                ],
            )
        ]
    }
    await middleware.aafter_model(state_git, MockRuntime())
    assert len(interrupt_calls) == 1, "git push must trigger interrupt even with allowlist match"
    assert interrupt_calls[0]["reviewConfigs"][0]["hideAllowAlways"] is True
    assert interrupt_calls[0]["reviewConfigs"][0]["sociallyIrreversible"] is True

    # 2. channel_notify tool call
    state_notify = {
        "messages": [
            AIMessage(
                content="Broadcasting alert.",
                tool_calls=[
                    ToolCall(
                        type="tool_call",
                        name="channel_notify",
                        args={"message": "Production deployment starting"},
                        id="call_channel_notify",
                    ),
                ],
            )
        ]
    }
    await middleware.aafter_model(state_notify, MockRuntime())
    assert len(interrupt_calls) == 2, "channel_notify must trigger interrupt even with allowlist match"
    assert interrupt_calls[1]["reviewConfigs"][0]["hideAllowAlways"] is True
    assert interrupt_calls[1]["reviewConfigs"][0]["sociallyIrreversible"] is True
