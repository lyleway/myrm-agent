"""The client callbacks of the ACP protocol that a host does not serve, each refused as ``method not found``.

[INPUT]
- acp (POS: ACP SDK; optional extra, imported when a refusal is raised)

[OUTPUT]
- RefusedCallbacks: the base of an ACP client; every callback it does not serve raises ``method not found``

[POS]
The part of the client protocol a host leaves out. The connection declares no terminal, no MCP client, no elicitation
and no file read, so a conforming agent never calls these callbacks. A client that serves the others inherits the
refusals, and so satisfies the protocol the SDK types its connection with, without a suppressed type error.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from acp import RequestError
    from acp.schema import (
        ConnectMcpResponse,
        CreateElicitationResponse,
        CreateTerminalResponse,
        DisconnectMcpResponse,
        KillTerminalResponse,
        ReadTextFileResponse,
        ReleaseTerminalResponse,
        TerminalOutputResponse,
        WaitForTerminalExitResponse,
    )


def _refuse(method: str) -> RequestError:
    """The refusal of ``method``: the JSON-RPC ``method not found`` the SDK answers a method its client lacks."""
    from acp import RequestError

    return RequestError.method_not_found(method)


class RefusedCallbacks:
    """Refuses each client callback of the protocol that a subclass does not serve, by its wire method name."""

    async def connect_mcp(self, *args: object, **kwargs: object) -> ConnectMcpResponse:
        raise _refuse("mcp/connect")

    async def disconnect_mcp(self, *args: object, **kwargs: object) -> DisconnectMcpResponse:
        raise _refuse("mcp/disconnect")

    async def mcp_message(self, *args: object, **kwargs: object) -> object:
        raise _refuse("mcp/message")

    async def notify_mcp(self, *args: object, **kwargs: object) -> None:
        raise _refuse("mcp/message")

    async def read_text_file(self, *args: object, **kwargs: object) -> ReadTextFileResponse:
        raise _refuse("fs/read_text_file")

    async def create_terminal(self, *args: object, **kwargs: object) -> CreateTerminalResponse:
        raise _refuse("terminal/create")

    async def terminal_output(self, *args: object, **kwargs: object) -> TerminalOutputResponse:
        raise _refuse("terminal/output")

    async def release_terminal(self, *args: object, **kwargs: object) -> ReleaseTerminalResponse | None:
        raise _refuse("terminal/release")

    async def wait_for_terminal_exit(self, *args: object, **kwargs: object) -> WaitForTerminalExitResponse:
        raise _refuse("terminal/wait_for_exit")

    async def kill_terminal(self, *args: object, **kwargs: object) -> KillTerminalResponse | None:
        raise _refuse("terminal/kill")

    async def create_elicitation(self, *args: object, **kwargs: object) -> CreateElicitationResponse:
        raise _refuse("elicitation/create")

    async def complete_elicitation(self, *args: object, **kwargs: object) -> None:
        raise _refuse("elicitation/complete")

    async def ext_method(self, method: str, params: object) -> dict[str, object]:
        raise _refuse(method)

    async def ext_notification(self, method: str, params: object) -> None:
        raise _refuse(method)
