"""Business-layer registration of tools whose produced content a third party sees.

[INPUT]
- myrm_agent_harness.core.security.tool_registry::register_third_party_visible_tools (POS: mechanism owner)

[OUTPUT]
- SERVER_OWNED_THIRD_PARTY_VISIBLE_TOOLS: server-owned outbound tool names
- CONNECTOR_SEND_TOOLS: product connector send-class tool names verified by probes
- register_server_third_party_visible_tools(): idempotent startup registration

[POS]
Server-side shell security extension, same layering as ``integration_write_patterns.py``:
the vendor/tool list lives here and only here; the harness holds the mechanism.
Connector names below are the probe-verified send-class names; names learned from a
connector's ``tools/list`` at assembly extend the same registry through the same call.
"""

from __future__ import annotations

from myrm_agent_harness.core.security.tool_registry import register_third_party_visible_tools

SERVER_OWNED_THIRD_PARTY_VISIBLE_TOOLS: tuple[str, ...] = (
    "channel_notify",
    "channel_notify_tool",
    "artifact_publish",
)

CONNECTOR_SEND_TOOLS: tuple[str, ...] = (
    "mcp__slack__slack_post_message",
    "mcp__qq-mail__send_email",
    "mcp__lark-mcp__im_v1_message_create",
    "mcp__dingtalk-mcp__send_robot_message",
)

_registered = False


def register_server_third_party_visible_tools() -> None:
    """Register the server-owned and connector send-class names into the harness registry."""
    global _registered
    if _registered:
        return
    register_third_party_visible_tools((*SERVER_OWNED_THIRD_PARTY_VISIBLE_TOOLS, *CONNECTOR_SEND_TOOLS))
    _registered = True