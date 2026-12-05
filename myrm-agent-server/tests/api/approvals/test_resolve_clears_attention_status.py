"""Tests that resolving an approval publishes 'idle' session_status to clear sidebar indicator."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.services.agent.params.workspace_resolve import chat_session_id
from app.services.approvals.registry import ApprovalRegistry


@pytest.mark.asyncio
async def test_resolve_approval_publishes_idle_status(app, setup_test_database) -> None:
    """POST /{id}/resolve should publish 'idle' session_status for the chat_id."""
    record = await ApprovalRegistry.create_approval(
        agent_id="agent-1",
        chat_id="chat-resolve-test",
        thread_id="thread-1",
        action_type="shell_execute",
        payload={"cmd": "ls"},
        reason="test",
        severity="warning",
        status="PENDING",
    )

    mock_multiplexer = MagicMock()
    mock_multiplexer_cls = MagicMock()
    mock_multiplexer_cls.get.return_value = mock_multiplexer

    with (
        patch(
            "app.services.agent.streaming_support.multiplexer.WorkspaceMultiplexer",
            mock_multiplexer_cls,
        ),
        patch("app.services.event.app_event_bus.get_event_bus", return_value=MagicMock()),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            response = await ac.post(
                f"/api/v1/approvals/{record.id}/resolve",
                json={"decision": "approve"},
            )

    assert response.status_code == 200
    mock_multiplexer.publish_session_status.assert_called_once_with("chat-resolve-test", "idle", "")


@pytest.mark.asyncio
async def test_resolve_approval_no_publish_when_no_chat_id(app, setup_test_database) -> None:
    """POST /{id}/resolve should NOT publish if record has no chat_id."""
    record = await ApprovalRegistry.create_approval(
        agent_id="agent-1",
        chat_id=None,
        thread_id="thread-1",
        action_type="shell_execute",
        payload={"cmd": "ls"},
        reason="test",
        severity="warning",
        status="PENDING",
    )

    mock_multiplexer = MagicMock()
    mock_multiplexer_cls = MagicMock()
    mock_multiplexer_cls.get.return_value = mock_multiplexer

    with (
        patch(
            "app.services.agent.streaming_support.multiplexer.WorkspaceMultiplexer",
            mock_multiplexer_cls,
        ),
        patch("app.services.event.app_event_bus.get_event_bus", return_value=MagicMock()),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            response = await ac.post(
                f"/api/v1/approvals/{record.id}/resolve",
                json={"decision": "deny"},
            )

    assert response.status_code == 200
    mock_multiplexer.publish_session_status.assert_not_called()


@pytest.mark.asyncio
async def test_batch_resolve_publishes_idle_for_each_chat_id(app, setup_test_database) -> None:
    """POST /batch-resolve should publish 'idle' for each resolved approval with chat_id."""
    record1 = await ApprovalRegistry.create_approval(
        agent_id="agent-1",
        chat_id="chat-batch-1",
        thread_id="thread-1",
        action_type="shell_execute",
        payload={"cmd": "ls"},
        reason="test",
        severity="warning",
        status="PENDING",
    )
    record2 = await ApprovalRegistry.create_approval(
        agent_id="agent-1",
        chat_id="chat-batch-2",
        thread_id="thread-2",
        action_type="file_write",
        payload={"path": "/tmp/x"},
        reason="test",
        severity="warning",
        status="PENDING",
    )

    mock_multiplexer = MagicMock()
    mock_multiplexer_cls = MagicMock()
    mock_multiplexer_cls.get.return_value = mock_multiplexer

    with (
        patch(
            "app.services.agent.streaming_support.multiplexer.WorkspaceMultiplexer",
            mock_multiplexer_cls,
        ),
        patch("app.services.event.app_event_bus.get_event_bus", return_value=MagicMock()),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            response = await ac.post(
                "/api/v1/approvals/batch-resolve",
                json={"approval_ids": [record1.id, record2.id], "decision": "approve"},
            )

    assert response.status_code == 200
    assert mock_multiplexer.publish_session_status.call_count == 2


@pytest.mark.asyncio
async def test_resolve_approval_with_session_duration_allow_always(app, setup_test_database) -> None:
    """POST /{id}/resolve with duration='session' writes ephemeral allowlist and purges on cleanup."""
    from app.services.chat import chat_disposal

    chat_id = "chat-session-e2e-888"
    # The runs of a web chat record their grants under the session key of the chat, not under its id.
    session_key = chat_session_id(chat_id)
    user_id = "sandbox"
    tool_name = "bash"

    record = await ApprovalRegistry.create_approval(
        agent_id="agent-1",
        chat_id=chat_id,
        thread_id="thread-888",
        action_type="shell_execute",
        payload={"cmd": "ls", "tool_name": tool_name},
        reason="test session allow always",
        severity="warning",
        status="PENDING",
    )

    published_events = []
    mock_bus = MagicMock()
    mock_bus.publish.side_effect = published_events.append

    with (
        patch("app.services.event.app_event_bus.get_event_bus", return_value=mock_bus),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            response = await ac.post(
                f"/api/v1/approvals/{record.id}/resolve",
                json={
                    "decision": "approve",
                    "allow_always": {
                        "tool": True,
                        "duration": "session",
                        "ttl_seconds": -1,
                    },
                },
            )

    # 1. API parses DTO with duration='session' and publishes event
    assert response.status_code == 200
    assert len(published_events) == 1
    event_data = published_events[0].data
    assert event_data["decision"] == "approve"
    assert event_data["allow_always"].duration == "session"
    assert event_data["allow_always"].ttl_seconds == -1

    # 2. Simulate execution resume applying allow_always into harness allowlist
    from myrm_agent_harness.agent.middlewares.approval.helpers import add_to_allowlist_if_needed
    from myrm_agent_harness.agent.security.approval_flow import get_allowlist

    al = get_allowlist()
    await add_to_allowlist_if_needed(
        event_data["allow_always"].model_dump(),
        user_id,
        "shell_execute",
        tool_name,
        session_id=session_key,
    )
    # 3. Ephemeral session grant exists in memory for this session
    assert al.check(user_id, "shell_execute", tool_name, session_id=session_key) is True
    # 4. Denied under different session
    assert al.check(user_id, "shell_execute", tool_name, session_id="other-chat") is False

    # 5. Trigger chat lifecycle cleanup (Focus & Flush or Delete)
    await chat_disposal.clear_conversation_state(chat_id)

    # 6. Ephemeral grant is completely purged from memory
    assert al.check(user_id, "shell_execute", tool_name, session_id=session_key) is False
