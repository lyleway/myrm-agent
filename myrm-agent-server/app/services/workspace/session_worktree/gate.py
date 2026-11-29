"""Which connections may act with the user's own accounts and shell through a session's copies, and why not.

[INPUT]
- app.core.security.host_trust::zone_trusts_host_tools (POS: whether a connection is trusted with the machine's own tools)
- app.platform_utils.deployment_capabilities::get_deployment_capabilities (POS: what this deployment is allowed to do)

[OUTPUT]
- Unavailable: the reasons an action is refused (the deployment, or the connection)
- delivery_unavailable: why pushing a copy's branch or opening a pull request is refused, or ``None``
- setup_command_unavailable: why the user's setup command is not run for a new copy, or ``None``

[POS]
Isolating a copy, reading it, diffing it and committing in it change nothing outside the host and are open to every
connection that can reach the chat. Two things reach beyond it, both as the user: delivery uses the user's git account
and ``gh`` login, and the setup command is a shell line of the user's. They are offered where the machine is the user's
(not a managed sandbox) and to a connection the server trusts with the agent's own shell tools, which a remote one is not.
"""

from __future__ import annotations

from enum import StrEnum

from app.core.security.host_trust import zone_trusts_host_tools
from app.platform_utils.deployment_capabilities import get_deployment_capabilities


class Unavailable(StrEnum):
    DEPLOYMENT = "deployment"
    REMOTE = "remote"


def delivery_unavailable(trust_zone: str | None) -> Unavailable | None:
    if not get_deployment_capabilities().allows_account_delivery:
        return Unavailable.DEPLOYMENT
    return None if zone_trusts_host_tools(trust_zone) else Unavailable.REMOTE


def setup_command_unavailable(trust_zone: str | None) -> Unavailable | None:
    if not get_deployment_capabilities().allows_interactive_terminal:
        return Unavailable.DEPLOYMENT
    return None if zone_trusts_host_tools(trust_zone) else Unavailable.REMOTE
