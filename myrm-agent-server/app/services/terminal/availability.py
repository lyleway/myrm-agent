"""Whether this server can offer a terminal to one connection, and if not, why.

[INPUT]
- app.core.security.host_trust::zone_trusts_host_tools (POS: whether a connection is trusted with the machine's own tools)
- myrm_agent_harness.api.terminal::terminal_supported (POS: whether this host can create pseudo terminals)
- app.platform_utils.deployment_capabilities::get_deployment_capabilities (POS: what this deployment is allowed to do)

[OUTPUT]
- Unavailable: the reasons a terminal cannot be offered
- terminal_unavailable: the reason, or ``None`` when a terminal can be opened

[POS]
The one question every terminal entry point asks first, so that the availability answer, the REST gate and the
WebSocket gate can never disagree about it. A terminal is a keyboard on this machine: it is offered to a connection the
server trusts with shell tools, which is the rule the agent's own shell tool follows, and to no connection whose origin
the server could not tell.
"""

from __future__ import annotations

from enum import StrEnum

from myrm_agent_harness.api.terminal import terminal_supported

from app.core.security.host_trust import zone_trusts_host_tools
from app.platform_utils.deployment_capabilities import get_deployment_capabilities


class Unavailable(StrEnum):
    """Why a terminal cannot be offered."""

    DEPLOYMENT = "deployment"
    REMOTE = "remote"
    HOST = "host"


def terminal_unavailable(trust_zone: str | None) -> Unavailable | None:
    """Why this server cannot open a terminal for a connection of ``trust_zone``, or ``None`` when it can.

    ``DEPLOYMENT``: the deployment does not give users a shell (a managed sandbox). ``REMOTE``: the connection comes
    through a public ingress or a remote bind, where shell tools are withheld, or its origin is not known. ``HOST``: the
    machine has no pseudo terminal facility the server can use (a Windows host without pywinpty).
    """
    if not get_deployment_capabilities().allows_interactive_terminal:
        return Unavailable.DEPLOYMENT
    if not zone_trusts_host_tools(trust_zone):
        return Unavailable.REMOTE
    if not terminal_supported():
        return Unavailable.HOST
    return None
