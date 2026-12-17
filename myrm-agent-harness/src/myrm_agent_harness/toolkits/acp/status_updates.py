"""ACP status_update vocabulary: the notices a turn reports to its host, and the factories that build them.

Each notice names what a turn lacked: its conversation with the agent was not continued, it ended without a
finished reply, or something the host offered it never reached the agent.


[INPUT]
- myrm_agent_harness.toolkits.acp.types::RuntimeEvent, RuntimeEventType, create_event (POS: ACP runtime type definitions layer)

[OUTPUT]
- ContinuityStatus: status_update statuses for an agent conversation that could not be continued
- StopReason: how an agent ended a turn (the ``stop_reason`` of ``done``), in the vocabulary of ACP, and the notice each unfinished ending earns
- IMAGES_NOT_SENT_STATUS, images_not_sent_event: the status_update telling that a turn's images were not handed to the agent
- MCP_NOT_ATTACHED_STATUS, mcp_not_attached_event: the status_update naming the MCP servers a host offered a turn that the agent was not given
- UNAPPROVED_WRITE_STATUS, unapproved_write_event: the status_update telling that a write of a ``safe`` agent completed without a permission the host gave it.
- ROOTS_NOT_ATTACHED_STATUS, roots_not_attached_event: the status_update telling that the extra folders a host offered a turn were not handed to the agent

[POS]
ACP status_update vocabulary layer: the notices a turn reports to its host. The core type definitions live in
types.py.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum

from myrm_agent_harness.toolkits.acp.types import RuntimeEvent, RuntimeEventType, create_event


class ContinuityStatus(StrEnum):
    """``status_update`` statuses telling that the conversation an agent recorded earlier is not continued."""

    SESSION_EXPIRED = "session_expired"
    WORKSPACE_CHANGED = "session_workspace_changed"

    @classmethod
    def of(cls, status: object) -> ContinuityStatus | None:
        """The continuity status that ``status`` stands for, or None for any other status."""
        if not isinstance(status, str):
            return None
        try:
            return cls(status)
        except ValueError:
            return None


class StopReason(StrEnum):
    """How an agent ended a turn: the ``stop_reason`` of ``done``, in the vocabulary of ACP's ``PromptResponse``.

    ``end_turn`` is the normal end. The others tell the person that the reply is not what a finished turn leaves:
    ``max_tokens`` cut it off, ``max_turn_requests`` stopped it at the agent's own limit, ``refusal`` declined it (and
    the agent dropped the prompt from its context); ``cancelled`` is the host's own stop.
    """

    END_TURN = "end_turn"
    MAX_TOKENS = "max_tokens"
    MAX_TURN_REQUESTS = "max_turn_requests"
    REFUSAL = "refusal"
    CANCELLED = "cancelled"

    @classmethod
    def of(cls, stop_reason: object) -> StopReason | None:
        """The stop reason that ``stop_reason`` stands for, or None for any other value."""
        if not isinstance(stop_reason, str):
            return None
        try:
            return cls(stop_reason)
        except ValueError:
            return None

    @property
    def notice(self) -> str | None:
        """The kind of notice (``delegation_<agent>_<kind>``) a person is shown for a turn that ended this way.

        None when there is nothing to say: the turn finished, or the person stopped it.
        """
        return _STOP_NOTICES.get(self)


_STOP_NOTICES: dict[StopReason, str] = {
    StopReason.MAX_TOKENS: "max_tokens",
    StopReason.MAX_TURN_REQUESTS: "turn_limit",
    StopReason.REFUSAL: "refusal",
}

# The ``status_update`` status of a turn whose images were not handed to the agent (its backend or the agent itself
# takes none); the agent still has the image's location in the prompt.
IMAGES_NOT_SENT_STATUS = "images_not_sent"

# The ``status_update`` status of a turn that ran without MCP servers its host offered: an ACP agent without
# ``mcpCapabilities.http`` cannot connect to an HTTP server, and a CLI that is not Claude Code reads no MCP
# configuration. The update names the servers, so a host tells its user instead of letting an answer silently
# lack what the server would have given.
MCP_NOT_ATTACHED_STATUS = "mcp_not_attached"

# The ``status_update`` status of a turn whose extra folders (``run_turn(roots=...)``) were not handed to the agent: its
# backend, or the ACP agent itself, takes only the folder it starts in. The update counts them, so a host tells its
# user that the agent cannot reach them instead of letting an answer silently lack their files.
ROOTS_NOT_ATTACHED_STATUS = "roots_not_attached"

# The ``status_update`` status of a write a ``safe`` agent completed without a permission the host gave it: the agent
# acted on a permission of its own settings, past the host. The turn is not stopped; the host reports it for the user.
UNAPPROVED_WRITE_STATUS = "unapproved_write"


def images_not_sent_event(session_id: str, images: int) -> RuntimeEvent:
    """The notice that the ``images`` image files of a turn were not handed to the agent."""
    return create_event(RuntimeEventType.STATUS_UPDATE, session_id, status=IMAGES_NOT_SENT_STATUS, images=images)


def roots_not_attached_event(session_id: str, roots: int) -> RuntimeEvent:
    """The notice that the ``roots`` extra folders of a turn were not handed to the agent."""
    return create_event(RuntimeEventType.STATUS_UPDATE, session_id, status=ROOTS_NOT_ATTACHED_STATUS, roots=roots)


def unapproved_write_event(session_id: str, tool_call_id: str) -> RuntimeEvent:
    """The notice that the write of the tool call ``tool_call_id`` completed without a permission the host gave it."""
    return create_event(
        RuntimeEventType.STATUS_UPDATE, session_id, status=UNAPPROVED_WRITE_STATUS, tool_call_id=tool_call_id
    )


def mcp_not_attached_event(session_id: str, servers: Sequence[str]) -> RuntimeEvent:
    """The notice that the MCP servers named ``servers`` were not handed to the agent."""
    return create_event(
        RuntimeEventType.STATUS_UPDATE, session_id, status=MCP_NOT_ATTACHED_STATUS, servers=list(servers)
    )
