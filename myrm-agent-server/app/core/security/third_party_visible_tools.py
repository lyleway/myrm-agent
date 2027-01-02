"""Business-layer registration of tools whose produced content a third party sees.

[INPUT]
- myrm_agent_harness.core.security.tool_registry::register_third_party_visible_tools (POS: mechanism owner)
- myrm_agent_harness.toolkits.mcp.config::mcp_tool_name (POS: the one composition of the name the model sees for a connector tool)

[OUTPUT]
- SERVER_OWNED_THIRD_PARTY_VISIBLE_TOOLS: server-owned outbound tool names
- CONNECTOR_SEND_TOOLS: per connector, the tools that hand content to other people, each with the reason it is listed
- connector_send_tool_names(): the names the model sees for those tools
- register_server_third_party_visible_tools(): idempotent startup registration

[POS]
Server-side shell security extension, same layering as ``integration_write_patterns.py``:
the vendor/tool list lives here and only here; the harness holds the mechanism.
A connector tool is listed when running it puts content the model chose in front of someone else and
that delivery cannot be taken back: a message, a notice, an invitation, a share. Writes into shared
working data (tasks, tables, projects) are not listed; they stay with the generic write approval.
Entries are keyed by the connector name the catalog saves (``mcp_config.name``) and the tool name the
package publishes. The registry compares whole strings and the assembly folds the server name
(``mcp_tool_name``), so the name the model sees is computed from the pair, never typed.
The tool names were read from the published packages the catalog launches (the Slack package is not on npm,
so that entry's name could not be checked); the registration test pins those launch arguments, so a catalog
change turns it red until the names are checked again.
"""

from __future__ import annotations

from collections.abc import Mapping

from myrm_agent_harness.core.security.tool_registry import register_third_party_visible_tools
from myrm_agent_harness.toolkits.mcp.config import mcp_tool_name

SERVER_OWNED_THIRD_PARTY_VISIBLE_TOOLS: tuple[str, ...] = (
    "channel_notify",
    "channel_notify_tool",
    "artifact_publish",
)

CONNECTOR_SEND_TOOLS: Mapping[str, Mapping[str, str]] = {
    "slack": {
        "slack_post_message": "posts into a channel the workspace members read",
    },
    "qq-mail": {
        "send_email": "mails the recipients the model names",
    },
    "lark-mcp": {
        "im.v1.message.create": "sends a chat message",
        "im.v1.chat.create": "creates a group chat and invites the named users into it",
        "drive.v1.permissionMember.create": "gives other people access to a document",
    },
    "dingtalk-mcp": {
        "sendMessageToGroupByRobot": "posts a message into a group chat",
        "batchSendMessageToUsersByRobot": "messages individual users",
        "sendMessageToGroupByCustomRobot": "posts into a group through a custom robot",
        "sendDINGMessageByRobot": "rings users with a DING reminder",
        "sendNotice": "pushes a work notice to users, departments or everyone",
        "sendServiceWindowMessage": "messages one follower of a service window",
        "batchSendServiceWindowMessage": "messages many followers of a service window",
        "createReport": "files a work report to the recipients it names",
        "mcp_dingtalk-honor_grantHonor": "grants an honor, pushes it to the employee and can announce it in groups",
        "createEvent": "creates a calendar event and invites its attendees",
        "updateEvent": "changes the details of an event its attendees see",
        "deleteEvent": "deletes an event its attendees see and can pop a notice up for them",
        "addAttendee": "invites people to an event and can notify them by pop-up and by chat",
        "removeAttendee": "removes people from an event and can notify them by pop-up and by chat",
    },
}


def connector_send_tool_names() -> tuple[str, ...]:
    """Return the name the model sees for every listed connector tool."""
    return tuple(mcp_tool_name(server, tool) for server, tools in CONNECTOR_SEND_TOOLS.items() for tool in tools)


def register_server_third_party_visible_tools() -> None:
    """Register the server-owned and connector send-class names into the harness registry idempotently."""
    register_third_party_visible_tools((*SERVER_OWNED_THIRD_PARTY_VISIBLE_TOOLS, *connector_send_tool_names()))
