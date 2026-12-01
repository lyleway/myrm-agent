"""Public Protocol definitions for framework extension points.

Implement these protocols in your application layer to plug custom backends
into the harness without modifying core engine code.
"""

from __future__ import annotations

from myrm_agent_harness.agent.event_log.protocols import EventLogBackend
from myrm_agent_harness.agent.extensions.protocols import AgentExtension
from myrm_agent_harness.backends.commerce.protocols import (
    MerchantBackendProtocol,
    StorefrontBackendProtocol,
)
from myrm_agent_harness.backends.profiles.protocols import AgentProfileBackend
from myrm_agent_harness.backends.secrets.protocols import AgentSecretBackend
from myrm_agent_harness.backends.skills.protocols import SkillBackend
from myrm_agent_harness.core.hooks.types import HookEvent, HookRegistryProtocol, HookResult
from myrm_agent_harness.toolkits.cron.protocols import CronStore
from myrm_agent_harness.toolkits.kanban.protocols import KanbanStore

StorefrontBackend = StorefrontBackendProtocol
MerchantBackend = MerchantBackendProtocol

__all__ = [
    "AgentExtension",
    "AgentProfileBackend",
    "AgentSecretBackend",
    "CronStore",
    "EventLogBackend",
    "HookEvent",
    "HookRegistryProtocol",
    "HookResult",
    "KanbanStore",
    "MerchantBackend",
    "MerchantBackendProtocol",
    "SkillBackend",
    "StorefrontBackend",
    "StorefrontBackendProtocol",
]
