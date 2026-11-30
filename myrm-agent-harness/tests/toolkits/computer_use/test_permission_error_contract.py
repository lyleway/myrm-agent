"""Tests for the desktop permission error contract.

A missing Accessibility permission is recoverable once the user grants it. The message has the agent ask for the grant
and repeat the call afterwards, which is what the desktop control rule says, and it carries no instruction that
contradicts that rule.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.computer_use.dref.errors import AXPermissionRequiredError


def test_message_asks_the_user_to_grant_access_and_reply() -> None:
    """Who acts and what comes back must be explicit, or a weak model keeps calling the tool without asking."""
    message = str(AXPermissionRequiredError("macOS"))

    assert "Accessibility permission required on macOS" in message
    assert "Ask the user to grant access" in message
    assert "reply when done" in message


def test_message_repeats_the_call_instead_of_restating_the_request() -> None:
    """After the reply the original request goes on with the same call; the user is not asked to start over."""
    message = str(AXPermissionRequiredError("macOS"))

    assert "continue their original request" in message
    assert "calling this tool again with the same arguments" in message


@pytest.mark.parametrize("contradiction", ["do NOT end the turn", "start over", "desktop_vision_tool"])
def test_message_carries_no_instruction_the_rule_contradicts(contradiction: str) -> None:
    """A turn cannot wait for the grant, so the message must not tell the agent to keep going or to fall back to vision."""
    assert contradiction not in str(AXPermissionRequiredError("macOS"))


def test_message_includes_settings_deeplink_when_known() -> None:
    """A concrete Settings URL is actionable; a vague 'System Settings' is not."""
    message = str(AXPermissionRequiredError("macOS", "x-apple.systempreferences:Privacy_Accessibility"))

    assert "grant access via x-apple.systempreferences:Privacy_Accessibility (or System Settings)" in message


def test_message_falls_back_when_no_deeplink() -> None:
    """Platforms without a deep link must still produce an actionable instruction."""
    message = str(AXPermissionRequiredError("Linux"))

    assert "grant access in System Settings" in message
    # The repeat instruction must not depend on the deep link being available.
    assert "calling this tool again with the same arguments" in message
