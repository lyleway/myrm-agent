"""Whether an MCP server is refusing the credentials its transport presents.

[INPUT]
- auth_notify::notify_mcp_auth_expired (POS: the one channel that turns a lost authorization into a user-facing notice)
- errors::MCPToolFailure (POS: the marked ``str`` a failed call is rendered as)

[OUTPUT]
- MCPAuthState: one server's refusal state, fed by the status of every HTTP response of its transport
- reauthorization_failure: what the model is told when a call fails because the server refuses our credentials

[POS]
MCP auth layer. The status of the HTTP response is the only reliable evidence of a refused credential: the MCP SDK
reports a ``401`` on a streamable-HTTP request as a generic JSON-RPC error and swallows one on an SSE message post, so
no error type or text identifies it. A server is identified by its configured name, as it is everywhere a user meets
it (the re-authorization toast, the OAuth status), so every session of one name shares one state: the latest answer
the server gave about our credentials wins.
"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import TYPE_CHECKING

from . import auth_notify
from .errors import MCPToolFailure

if TYPE_CHECKING:
    import httpx2

_UNAUTHORIZED = 401
_CHALLENGE_MAX_CHARS = 200


def reauthorization_failure(server_name: str) -> MCPToolFailure:
    """The text for the model when *server_name* refuses our credentials; it names the server the user gave."""
    return MCPToolFailure(
        f"MCP server '{server_name}' requires re-authorization. "
        "Ask the user to re-authorize the connection, then ask me to retry."
    )


class MCPAuthState:
    """Whether one server's latest answer refused our credentials, and whether the user was told.

    A ``401`` marks the server and a ``2xx`` clears it; any other status says nothing about credentials (a ``403`` is
    a permission, a ``5xx`` an outage). The user is notified once per refusal: repeated refusals of the same loss stay
    silent, and a recovery re-arms the notice for the next loss.
    """

    __slots__ = ("_announced", "_detail", "_required", "server_name")

    def __init__(self, server_name: str) -> None:
        self.server_name = server_name
        self._required = False
        self._announced = False
        self._detail = ""

    @property
    def required(self) -> bool:
        """True while the server's latest answer to our credentials was a refusal."""
        return self._required

    @property
    def detail(self) -> str:
        """What the refusal looked like on the wire, for logs and the notice; empty when none is standing."""
        return self._detail

    def observe(self, status_code: int, challenge: str | None = None) -> None:
        """Record the status of one HTTP response of this server's transport."""
        if status_code == _UNAUTHORIZED:
            self._required = True
            self._detail = f"HTTP 401 ({challenge[:_CHALLENGE_MAX_CHARS]})" if challenge else "HTTP 401"
        elif 200 <= status_code < 300:
            self.reset()

    async def on_response(self, response: httpx2.Response) -> None:
        """``httpx2`` response hook: runs for every response of the transport before the SDK reads it."""
        self.observe(response.status_code, response.headers.get("www-authenticate"))

    def announce(self) -> bool:
        """Notify the user that the server needs re-authorization; True only the first time per refusal."""
        if not self._required or self._announced:
            return False
        self._announced = True
        auth_notify.notify_mcp_auth_expired(self.server_name, self._detail)
        return True

    def reset(self) -> None:
        """Forget the refusal, e.g. after the user re-authorized or the server accepted a request."""
        self._required = False
        self._announced = False
        self._detail = ""

    async def guard_call(self, call: Awaitable[object]) -> object:
        """Await a tool call; if it failed while the server refuses our credentials, report that instead.

        The failure itself says nothing useful to the model (a generic error, or a timeout on SSE), and the user has
        to be told once. A call that returned a result is left alone: a refusal that arrived after it concerns the
        next call.
        """
        try:
            result = await call
        except Exception:
            if not self._required:
                raise
        else:
            if not (self._required and isinstance(result, MCPToolFailure)):
                return result
        self.announce()
        return reauthorization_failure(self.server_name)
