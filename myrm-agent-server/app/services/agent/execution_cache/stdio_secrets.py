"""The secrets an agent's stdio MCP servers are launched with, as the execution fingerprint follows them.

[INPUT]
- app.database.connection::get_session (POS: async session of the backend database)
- app.database.models::AgentSecret (POS: the table of agents' encrypted secrets)

[OUTPUT]
- read_stdio_secrets_digest: digest of the stored values of the secrets a wrapper's stdio servers declare, ``""`` when it has none

[POS]
Server business layer. A stdio MCP server receives its ``required_secrets`` in its environment when the execution unit
is assembled, and the pool keys its process by that environment: a unit assembled before the user changed a secret
keeps serving through the old process. The digest is read from the table that holds the secrets, so every backend
process sees every writer's change (a counter kept in one process would miss another's), and callers hand it to
``compute_execution_fingerprint`` the way they hand it ``has_active_goal``. It is read before the unit is assembled,
so a secret saved in between is seen as a change by the next turn and costs one more rebuild, never a stale unit.
HTTP servers read their secrets as each request goes out, and secrets no stdio server declares do not reach a process,
so neither is followed. The digest covers what the table stores; a secret that points outside it (``op://``, ``bw://``)
is followed as a reference, not as the value it resolves to.
"""

from __future__ import annotations

import hashlib
from collections.abc import Collection
from typing import TYPE_CHECKING

from sqlalchemy import select

from app.database.connection import get_session
from app.database.models import AgentSecret

if TYPE_CHECKING:
    from app.ai_agents.general_agent.agent import GeneralAgent


async def read_stdio_secrets_digest(agent_wrapper: GeneralAgent) -> str:
    """Digest of the stored values of the secrets the agent's stdio MCP servers declare, ``""`` when none is declared."""
    agent_id = agent_wrapper.agent_id
    declared = {key for cfg in agent_wrapper.mcp_config or [] if cfg.type == "stdio" for key in cfg.required_secrets or []}
    if not agent_id or not declared:
        return ""
    return await _stored_values_digest(agent_id, declared)


async def _stored_values_digest(agent_id: str, keys: Collection[str]) -> str:
    # The stored value is the ciphertext: every save writes a fresh one, and the digest never handles a plaintext secret.
    async with get_session() as db:
        result = await db.execute(
            select(AgentSecret.secret_key, AgentSecret.secret_value)
            .where(AgentSecret.agent_id == agent_id, AgentSecret.secret_key.in_(keys))
            .order_by(AgentSecret.secret_key)
        )
        rows = result.all()
    digest = hashlib.sha256()
    for key, value in rows:
        digest.update(f"{key}\0{value}\0".encode())
    return digest.hexdigest()
