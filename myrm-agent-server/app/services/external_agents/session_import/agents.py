"""The agents of this machine whose saved conversations can be listed and brought in.

[INPUT]
- myrm_agent_harness.api::SessionSource, open_session_source (POS: the source of saved sessions that belongs to a configured agent)
- myrm_agent_harness.toolkits.acp.drivers::command_driver (POS: the contract of every known agent)
- app.ai_agents.general_agent.external_agents::agent_runtime_configs, resolve_external_agent_backends (POS: the agents a chat can run, as they are run)
- app.core.channel_bridge.config_loader::load_user_config_entry (POS: the user's external agents, read without the model-provider config the full bundle needs)
- app.core.channel_bridge.executor_helpers::extract_external_agents (POS: the agent entries of the user's config)
- .errors::SessionImportError, SessionImportFailure

[OUTPUT]
- ImportableAgent: an agent, the kind of backend it is, and the source of its saved conversations
- importable_agents: every agent that keeps conversations a host may read
- importable_agent: the one named, or a refusal

[POS]
The same agents a chat delegates to (the user's configured ones, or the CLIs found on this machine when none is
configured), each as it is run: its account and its command decide whose conversations are read. An agent that keeps
none a host may read is left out rather than listed and refused.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

from myrm_agent_harness.api import open_session_source
from myrm_agent_harness.toolkits.acp.drivers import command_driver
from myrm_agent_harness.utils.crypto import DecryptionError

from app.ai_agents.general_agent.external_agents import agent_runtime_configs, resolve_external_agent_backends
from app.core.channel_bridge.config_loader import load_user_config_entry
from app.core.channel_bridge.executor_helpers import extract_external_agents

from .errors import SessionImportError, SessionImportFailure

if TYPE_CHECKING:
    from myrm_agent_harness.api import SessionSource

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ImportableAgent:
    name: str
    # The kind of agent it is: a known agent's name (``claude``, ``codex``, ``qwen``), else the transport it was set up with.
    backend: str
    source: SessionSource

    @property
    def needs_folder(self) -> bool:
        return self.source.needs_folder

    def scope(self, folder: str | None) -> str | None:
        """The folder a request asks about, as the source takes it.

        Raises:
            SessionImportError: the agent answers for one folder at a time and none was named, or what was named is not a path.
        """
        named = os.path.expanduser((folder or "").strip())
        if not named:
            if self.needs_folder:
                raise SessionImportError(
                    SessionImportFailure.FOLDER_REQUIRED, f"Agent '{self.name}' answers for one folder at a time"
                )
            return None
        if not os.path.isabs(named):
            raise SessionImportError(SessionImportFailure.INVALID_FOLDER, "The folder must be an absolute path")
        return os.path.normpath(named)


async def _configured_agents() -> list[dict[str, object]] | None:
    """The agents the user set up, read alone: the full config bundle also resolves a model and fails while no provider is set.

    An entry sealed under a key this install no longer has reads as "none set up", as it does for a chat.
    """
    try:
        entry = await load_user_config_entry("externalAgents")
    except DecryptionError:
        logger.warning("External agents could not be decrypted; the CLIs found on this machine are offered instead")
        return None
    return extract_external_agents(entry)


async def importable_agents() -> list[ImportableAgent]:
    agent_cfgs = await resolve_external_agent_backends(await _configured_agents())
    agents: list[ImportableAgent] = []
    for name, config in agent_runtime_configs(agent_cfgs or []).items():
        source = open_session_source(name, config)
        if source is None:
            continue
        spec = command_driver(config.command)
        agents.append(ImportableAgent(name, spec.backend if spec is not None else config.backend_type, source))
    return agents


async def importable_agent(name: str) -> ImportableAgent:
    agent = next((agent for agent in await importable_agents() if agent.name == name), None)
    if agent is None:
        raise SessionImportError(SessionImportFailure.AGENT_NOT_FOUND, f"No agent named '{name}' keeps sessions that can be read")
    return agent
