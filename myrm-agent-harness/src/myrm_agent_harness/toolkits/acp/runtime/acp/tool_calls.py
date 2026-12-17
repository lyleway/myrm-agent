"""What an ACP agent has said of each tool call of the running turn, merged by call id.

[INPUT]
- acp.schema::ToolCallUpdate (POS: ACP SDK wire types; imported lazily, the SDK is an optional extra)

[OUTPUT]
- as_tool_call_update: One call notification as the ``ToolCallUpdate`` it amounts to, with only the fields it sets.
- ToolCallLedger: The merged state of the tool calls of the running turn, by call id.

[POS]
ACP says that a field a notification omits keeps the value it had, and a permission request carries a ``ToolCallUpdate``
of which only the call id is required. The ledger keeps each call as its notifications have made it, so a request is
judged by the kind, the input and the files the agent said when the call started, not by what the request happens to
repeat. It is cleared at the start of each turn and bounded, so a long turn does not grow it without limit.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from acp.schema import ToolCallUpdate
    from pydantic import BaseModel

# The calls a turn keeps: an older call is forgotten, and a request for it is then judged by the request alone.
_CAPACITY = 512


def as_tool_call_update(notification: BaseModel) -> ToolCallUpdate:
    """``notification`` (a ``ToolCallStart`` or a ``ToolCallProgress``) as the ``ToolCallUpdate`` it amounts to."""
    from acp.schema import ToolCallUpdate

    fields = {name: getattr(notification, name) for name in notification.model_fields_set if name != "session_update"}
    return ToolCallUpdate(**fields)


class ToolCallLedger:
    """The merged state of each tool call of the running turn: the fields its notifications have set, by call id."""

    def __init__(self) -> None:
        self._calls: dict[str, ToolCallUpdate] = {}

    def begin_turn(self) -> None:
        self._calls.clear()

    def record(self, update: ToolCallUpdate) -> ToolCallUpdate:
        """Merge a notification into what is known of its call, and return the call as it now stands."""
        known = self._calls.pop(update.tool_call_id, None)
        merged = update if known is None else _overlay(known, update)
        # Re-inserted last, so the calls the agent is still working on are the ones kept longest.
        self._calls[update.tool_call_id] = merged
        if len(self._calls) > _CAPACITY:
            del self._calls[next(iter(self._calls))]
        return merged

    def complete(self, request: ToolCallUpdate) -> ToolCallUpdate:
        """``request`` with the fields it omits taken from what the agent said of its call before."""
        known = self._calls.get(request.tool_call_id)
        return request if known is None else _overlay(known, request)


def _overlay(base: ToolCallUpdate, change: ToolCallUpdate) -> ToolCallUpdate:
    """``base`` with each field ``change`` sets replaced by its value; the fields ``change`` omits stay as they were."""
    return base.model_copy(update={name: getattr(change, name) for name in change.model_fields_set})
