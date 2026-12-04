"""Tests ensuring chat session cleanup purges session allowlist grants and resets denial counters.

Guarantees zero privilege permanence across focus_flush_session, permanent delete,
and trash cleanup without leaking session-scoped entries in memory.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from myrm_agent_harness.agent.middlewares.approval.helpers import (
    _get_state,
    record_denial,
)
from myrm_agent_harness.agent.security.approval_flow import (
    AllowlistEntry,
    get_allowlist,
)

from app.services.agent.params.workspace_resolve import chat_session_id
from app.services.chat import chat_disposal


@pytest.mark.asyncio
async def test_clear_conversation_state_purges_session_allowlist_and_denial_counter() -> None:
    """clear_conversation_state must purge the grants and reset the denial counters the runs of a chat recorded.

    A web chat's runs record both under the session key of the chat, not under its id, so the test does the same.
    """
    user_id = "sandbox"
    target_chat = "chat_test_purge_101"
    other_chat = "chat_test_preserve_202"
    target_key = chat_session_id(target_chat)
    other_key = chat_session_id(other_chat)

    al = get_allowlist()

    # 1. Add session-scoped entries for target and other chat
    entry_target = AllowlistEntry(
        permission="shell_exec",
        tool_name="bash_test",
        session_id=target_key,
    )
    entry_other = AllowlistEntry(
        permission="shell_exec",
        tool_name="bash_test",
        session_id=other_key,
    )
    await al.add(user_id, entry_target)
    await al.add(user_id, entry_other)

    # 2. Record denials for target chat
    record_denial("bash_test", session_key=target_key)
    record_denial("bash_test", session_key=target_key)
    assert _get_state(target_key).consecutive == 2
    assert _get_state(target_key).total == 2

    # Verify both are initially granted
    assert al.check(user_id, "shell_exec", "bash_test", session_id=target_key) is True
    assert al.check(user_id, "shell_exec", "bash_test", session_id=other_key) is True

    # 3. Execute cleanup for target chat
    mock_cp = AsyncMock()
    mock_cp.adelete_thread = AsyncMock()

    with patch("app.platform_utils.get_checkpointer", return_value=mock_cp):
        await chat_disposal.clear_conversation_state(target_chat)

    # 4. Verify target chat grants are purged, other chat remains intact
    assert al.check(user_id, "shell_exec", "bash_test", session_id=target_key) is False
    assert al.check(user_id, "shell_exec", "bash_test", session_id=other_key) is True

    # 5. Verify denial counter for target chat is reset to 0
    assert _get_state(target_key).consecutive == 0
    assert _get_state(target_key).total == 0

    # Cleanup other chat
    await al.clear_session(user_id, other_key)
