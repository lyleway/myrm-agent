"""Tests for the server-side third-party-visible tool registration list."""

from __future__ import annotations

from app.core.security.third_party_visible_tools import (
    CONNECTOR_SEND_TOOLS,
    SERVER_OWNED_THIRD_PARTY_VISIBLE_TOOLS,
    register_server_third_party_visible_tools,
)


def test_server_registration_marks_every_listed_name() -> None:
    register_server_third_party_visible_tools()
    from myrm_agent_harness.core.security.tool_registry import (
        is_registered_third_party_visible,
    )

    for name in (*SERVER_OWNED_THIRD_PARTY_VISIBLE_TOOLS, *CONNECTOR_SEND_TOOLS):
        assert is_registered_third_party_visible(name), name


def test_server_registration_is_idempotent() -> None:
    register_server_third_party_visible_tools()
    register_server_third_party_visible_tools()


def test_lists_are_non_empty_and_disjoint() -> None:
    assert SERVER_OWNED_THIRD_PARTY_VISIBLE_TOOLS
    assert CONNECTOR_SEND_TOOLS
    assert not set(SERVER_OWNED_THIRD_PARTY_VISIBLE_TOOLS) & set(CONNECTOR_SEND_TOOLS)