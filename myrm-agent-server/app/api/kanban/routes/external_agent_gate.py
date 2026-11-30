"""Who may direct a task that runs on an external agent.

[INPUT]
- app.core.security.host_trust::trust_zone_of, zone_trusts_host_tools (POS: the one predicate behind every feature that acts as the user on this machine)
- app.api.kanban.http_common::get_kanban_service (POS: the stored task a request changes)

[OUTPUT]
- may_direct_external_agents: whether a connection may act as the user on this machine
- require_host_trust: refuses (409) a connection that may not
- require_host_trust_to_direct: the same refusal for a connection that assigns an external agent or changes what a task on one is told

[POS]
An external agent is the user's own CLI, run with the user's accounts and files, and a task runs it unattended. So the
connection that names the agent, or writes the words it will read (the task's own fields, a comment, a dependency, a
rejection reason, a spec or a decomposition applied to it, a plan revision), is the one acting as the user: a connection
the agent's own shell tool is closed to may not do either, whichever way the task is created or changed. Scheduling a task
that already exists (move, retry, approve) stays open to every connection. The refusal is a 409, never a 403: the web
client treats every 403 as a lost login and signs the user out, and a connection that may not direct an agent is still
signed in. A trusted connection is answered without reading the task.
"""

from __future__ import annotations

from fastapi import HTTPException
from starlette.requests import HTTPConnection

from app.api.kanban.http_common import get_kanban_service
from app.core.security.host_trust import trust_zone_of, zone_trusts_host_tools


def may_direct_external_agents(connection: HTTPConnection) -> bool:
    return zone_trusts_host_tools(trust_zone_of(connection))


def _refusal() -> HTTPException:
    return HTTPException(409, "An external agent can't be directed from a remote connection")


def require_host_trust(connection: HTTPConnection) -> None:
    if not may_direct_external_agents(connection):
        raise _refusal()


async def require_host_trust_to_direct(connection: HTTPConnection, *task_ids: str, assigning: bool = False) -> None:
    """Refuse a remote connection that assigns an external agent or changes what a task already on one is told."""
    if may_direct_external_agents(connection):
        return
    if assigning or await _any_runs_on_external_agent(task_ids):
        raise _refusal()


async def _any_runs_on_external_agent(task_ids: tuple[str, ...]) -> bool:
    service = get_kanban_service()
    for task_id in task_ids:
        task = await service.get_task(task_id)
        if task is not None and task.external_agent:
            return True
    return False
