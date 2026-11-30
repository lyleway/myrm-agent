"""Which connections may bring in the conversations an agent saved on this machine, and why not.

[INPUT]
- app.core.security.host_trust::zone_trusts_host_tools (POS: whether a connection is trusted with the machine's own tools)
- app.platform_utils.deployment_capabilities::get_deployment_capabilities (POS: what this deployment is allowed to do)

[OUTPUT]
- Unavailable: the reasons the import is refused (the deployment, or the connection)
- import_unavailable: why a connection may not list or import saved sessions, or ``None``

[POS]
What an agent saved is in the home of whoever owns the machine: its prompts, its file paths and what its tools printed.
It is offered where the machine is the user's (not a managed sandbox) and to a connection the server trusts with the
agent's own shell tools, which a remote one is not. This is the policy that keeps a remote browser from reading a
person's history, not a boundary against a process that already runs on the machine.
"""

from __future__ import annotations

from enum import StrEnum

from app.core.security.host_trust import zone_trusts_host_tools
from app.platform_utils.deployment_capabilities import get_deployment_capabilities


class Unavailable(StrEnum):
    DEPLOYMENT = "deployment"
    REMOTE = "remote"


def import_unavailable(trust_zone: str | None) -> Unavailable | None:
    if not get_deployment_capabilities().allows_session_import:
        return Unavailable.DEPLOYMENT
    return None if zone_trusts_host_tools(trust_zone) else Unavailable.REMOTE
