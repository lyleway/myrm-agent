"""Whether a connection is one the server trusts to act as the user on this machine.

[INPUT]
- myrm_agent_harness.agent.security.trust_context::RequestTrustContext (POS: which connections are denied shell tools)
- starlette.requests::HTTPConnection (POS: the common base of a request and a WebSocket, which carries the middleware's state)

[OUTPUT]
- zone_trusts_host_tools: ``True`` for a connection the server may hand the machine's own tools
- trust_zone_of: where the authentication middleware says a connection came from

[POS]
The one predicate behind every feature that acts as the user on this machine: the interactive terminal, the setup command
of a new session worktree, and delivering a session's branch with the user's own git account. It is the rule the agent's
shell tool follows, so a feature can never be open to a connection the agent's own tools are closed to.
"""

from __future__ import annotations

from myrm_agent_harness.agent.security.trust_context import RequestTrustContext
from starlette.requests import HTTPConnection


def trust_zone_of(connection: HTTPConnection) -> str | None:
    """The zone the authentication middleware recorded for the connection; ``None`` for one it did not describe."""
    zone = getattr(connection.state, "trust_zone", None)
    return zone if isinstance(zone, str) else None


def zone_trusts_host_tools(trust_zone: str | None) -> bool:
    """A zone that is missing, unknown, or one that withholds shell tools is refused.

    The context type reads a missing zone as the local one, so the absence is refused here, before it is asked.
    """
    if not trust_zone:
        return False
    try:
        return not RequestTrustContext.from_admission(trust_zone=trust_zone, admission_path=None).restrict_shell_tools
    except ValueError:
        return False
