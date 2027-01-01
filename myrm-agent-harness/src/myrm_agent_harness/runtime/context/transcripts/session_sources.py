"""The source of saved sessions that belongs to a configured agent.

[INPUT]
- toolkits.acp.drivers::command_driver (POS: The contract of every known agent: its login, launch, transport and permission facts)
- toolkits.acp.runtime._base::build_safe_env (POS: Base class for RuntimeBackend implementations)
- toolkits.acp.types::RuntimeConfig (POS: ACP runtime type definitions layer.)
- .acp_sessions::AcpSessionSource
- .claude_sessions::ClaudeSessionSource
- .codex_sessions::CodexSessionSource
- .sessions::SessionSource

[OUTPUT]
- open_session_source: the ``SessionSource`` of an agent, or None when it keeps no conversations a host may read

[POS]
runtime/context/transcripts/session_sources.py
Which agents keep readable conversations is decided here and nowhere else: a caller asks for a source and acts on None.
An agent is read the way its transport says (Codex's app server, an ACP agent's ``session/list``), and only Claude Code,
which has no command that lists its conversations, is read from its files. An agent whose adapter keeps one index for
every account (``bridge_state``) is read by none.
"""

from __future__ import annotations

from myrm_agent_harness.toolkits.acp.drivers import command_driver
from myrm_agent_harness.toolkits.acp.runtime._base import build_safe_env
from myrm_agent_harness.toolkits.acp.types import RuntimeConfig

from .acp_sessions import AcpSessionSource
from .claude_sessions import ClaudeSessionSource
from .codex_sessions import CodexSessionSource
from .sessions import SessionSource


def open_session_source(name: str, config: RuntimeConfig) -> SessionSource | None:
    """The conversations the agent ``name`` keeps, as a source to list and read; None for an agent that keeps none a host may read."""
    if config.command is None:
        return None
    spec = command_driver(config.command)
    if spec is not None and spec.bridge_state:
        # An import spawns the agent outside the ask-proof gate, and a record it writes names no account.
        return None
    match spec.transport if spec is not None else config.backend_type:
        case "app_server":
            return CodexSessionSource(name, config)
        case "acp":
            return AcpSessionSource(name, config)
    if spec is not None and spec.backend == "claude":
        return ClaudeSessionSource(spec.resolve_home(build_safe_env(config)))
    return None
