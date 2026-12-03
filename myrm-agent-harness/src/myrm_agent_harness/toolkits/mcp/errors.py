"""MCP error-handling types.

[INPUT]
- (none)

[OUTPUT]
- MCPRuntimePostureError: Raised when runtime surface scan blocks MCP tool registration.
- MCPToolListIncompleteError: Raised when a server's ``tools/list`` cannot be completed (endless or over-cap paging).
- MCPToolFailure: A tool-call failure rendered as text for the model; a marked ``str``.

[POS]
MCP-specific error types. `reraise_if_cancelled` stays out of here: `utils.runtime.cancellation` owns the
cancellation rule because both `toolkits.mcp` and `agent.middlewares` consume it, and a rule shared by two packages
cannot be hosted by either. Only types that are MCP's own belong in this module.
"""

from __future__ import annotations


class MCPRuntimePostureError(RuntimeError):
    """Runtime MCP instructions/tool descriptions failed security posture."""

    def __init__(self, message: str, *, server_name: str) -> None:
        super().__init__(message)
        self.server_name = server_name


class MCPToolListIncompleteError(RuntimeError):
    """A server's ``tools/list`` cannot be completed: it pages without end or past a cap.

    Raised instead of returning the pages read so far, because a partial catalogue is indistinguishable from a whole
    one to every caller that reads it.
    """

    def __init__(self, reason: str, *, server_name: str, listed: int) -> None:
        super().__init__(f"tools/list of MCP server '{server_name}' is incomplete after {listed} tool(s): {reason}")
        self.server_name = server_name
        self.listed = listed


class MCPToolFailure(str):
    """Failure text for the model that a non-model caller must not mistake for a result.

    ``wrap_tools_with_timeout`` turns timeouts and unsupported content into text, ``MCPAuthState.guard_call`` does the
    same for a lost authorization and ``session_loss`` for a session the server forgot, which is what a model needs to
    read. A Python script reaching the same tool through the IPC proxy needs an error instead, and cannot tell this
    text from a real result by its content.
    Being a ``str`` keeps every model-facing consumer (message content, serialization, logging) unchanged.
    """

    __slots__ = ()
