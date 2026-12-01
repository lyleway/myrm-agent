"""Whether an MCP server has forgotten the streamable-HTTP session its transport carries.

[INPUT]
- errors::MCPToolFailure (POS: the marked ``str`` a failed call is rendered as)
- session_actor_types::_ToolCall, _ResourceRead (POS: the queued calls whose failure is settled here)

[OUTPUT]
- SessionLossWatch: one actor's evidence that the server refused a request for its session, fed by the status of every
  HTTP response of its transport
- session_expired_failure: what the model is told when a call is refused because the server forgot the session
- settle_call_failure, settle_read_failure: fail one queued call or resource read and say whether the session must be
  rebuilt now

[POS]
MCP session layer. The status of the HTTP response is the only reliable evidence that the server forgot the session (see
``auth_state`` for the same argument about a refused credential): the MCP SDK words a body-less ``404`` ``Session
terminated`` and passes a JSON-RPC body (``Session not found`` from its own server) through untouched, so no error type
or text identifies it, and a code such as ``-32602`` is also the answer to an unknown tool. The session actor rebuilds
the session on the first such refusal instead of failing every call until the idle probe finds out, and never sends the
refused call again: whether a refused call may be replayed is the retry contract's to decide.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from .errors import MCPToolFailure

if TYPE_CHECKING:
    import httpx2

    from .session_actor_types import _ResourceRead, _ToolCall

logger = logging.getLogger(__name__)

# ``mcp.client.streamable_http.MCP_SESSION_ID``; the SDK stays unimported here, a test keeps the two equal.
_SESSION_ID_HEADER = "mcp-session-id"
_NOT_FOUND = 404


def session_expired_failure(server_name: str) -> MCPToolFailure:
    """The text for the model when *server_name* refused a call because it no longer knows the session."""
    return MCPToolFailure(
        f"MCP server '{server_name}' no longer recognizes this session (it restarted or the session expired), "
        "so this call was refused and returned no result. The connection is being re-established; call the tool again."
    )


def _is_method_not_found(failure: Exception) -> bool:
    """Whether the server answered that it does not implement the method.

    Some servers answer a method they lack with a ``404``; the session is fine and a rebuilt one would be refused the
    same way. The SDK passes a JSON-RPC body through as ``MCPError``, so its code says so.
    """
    from mcp import MCPError
    from mcp.types import METHOD_NOT_FOUND

    return isinstance(failure, MCPError) and failure.code == METHOD_NOT_FOUND


class SessionLossWatch:
    """Whether the server's latest answer to a request of this session was that it does not know the session.

    A ``404`` to a POST that carried the session id marks it and a ``2xx`` to a POST clears it: the transport spec makes
    ``404`` the answer to a session id the server forgot (restart, deployment, idle timeout). Anything else says nothing
    about the session. A ``404`` to a request without a session id is a missing route or method; a ``400`` is a
    malformed request or a refused protocol version, which a rebuilt session would meet again. Only a POST counts: the
    event-stream GET and the DELETE of a server that lacks those routes answer ``404`` or ``405`` for a live session.
    The evidence is spent by the first failure that reads it, so a refusal that did not end a call cannot rebuild the
    session for a later, unrelated failure.
    """

    __slots__ = ("_refused", "server_name")

    def __init__(self, server_name: str) -> None:
        self.server_name = server_name
        self._refused = False

    async def on_response(self, response: httpx2.Response) -> None:
        """``httpx2`` response hook: runs for every response of the transport before the SDK reads it."""
        request = response.request
        if request.method != "POST":
            return
        if response.status_code == _NOT_FOUND and _SESSION_ID_HEADER in request.headers:
            self._refused = True
        elif response.is_success:
            self._refused = False

    def take_loss(self, failure: Exception) -> bool:
        """Whether *failure* ended a request the server refused for its session; spends the evidence."""
        refused, self._refused = self._refused, False
        if not refused or _is_method_not_found(failure):
            return False
        logger.warning(
            "MCP session '%s' was refused by the server (HTTP 404 for its session id); reconnecting: %s",
            self.server_name,
            failure,
        )
        return True


def settle_call_failure(call: _ToolCall, failure: Exception, watch: SessionLossWatch) -> bool:
    """Fail *call*; True when the server forgot the session, which must be rebuilt before the next call.

    The model is told in words that the refused call produced nothing and asking again works, instead of the SDK's
    ``Session terminated``. Any other failure reaches the caller as it is.
    """
    lost = watch.take_loss(failure)
    if not call.future.done():
        if lost:
            call.future.set_result(session_expired_failure(watch.server_name))
        else:
            call.future.set_exception(failure)
    return lost


def settle_read_failure(read: _ResourceRead, failure: Exception, watch: SessionLossWatch) -> bool:
    """Fail *read* with its own error; True when the server forgot the session, which must be rebuilt now."""
    lost = watch.take_loss(failure)
    if not read.future.done():
        read.future.set_exception(failure)
    return lost
