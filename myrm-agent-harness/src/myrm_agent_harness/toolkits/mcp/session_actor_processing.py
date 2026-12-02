"""Post-processing of the tools a persistent session actor has just enumerated.

[INPUT]
- agent::MCPAgent (POS: MCP agent layer — shared tool post-processing)
- session_actor::MCPSessionActor (POS: MCP persistent-session layer; the actor whose settings and credential owner the tools are processed with)

[OUTPUT]
- process_actor_tools: the filtered, timeout-wrapped tools of a session, as the actor binds them at start and after a refresh

[POS]
Internal support module for ``session_actor.py`` and ``session_actor_tools.py``. The one place where the actor's own
settings (filters, timeouts, output cap) and the owner of its credentials meet the shared tool post-processing, so
the first start and a ``list_changed`` refresh cannot process the tools differently.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from langchain_core.tools import BaseTool

if TYPE_CHECKING:
    from .session_actor import MCPSessionActor


def process_actor_tools(actor: MCPSessionActor, raw_tools: Sequence[BaseTool]) -> list[BaseTool]:
    """Filter, prefix, sanitize and wrap *raw_tools* the way the actor's server is configured.

    The wrapped tools name the owner of the actor's credentials in the app views they emit, so a view's resource is
    read back through the session that made it.
    """
    # Imported when called: ``agent`` reaches the session actor through ``client``.
    from .agent import MCPAgent

    return MCPAgent.process_session_tools(
        raw_tools,
        actor.server_name,
        actor._tool_include,
        actor._tool_exclude,
        actor._execute_timeout,
        actor._max_output_chars,
        credential_owner=actor.credential_owner,
    )
