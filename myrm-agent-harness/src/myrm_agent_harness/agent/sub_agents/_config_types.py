"""Subagent configuration dataclass and dependency-injection protocols.

[INPUT]
- agent.sub_agents.budget_scaling.types::DEFAULT_MAX_CHILDREN_PER_AGENT
- core.config.model_identity::ModelPricing (POS: pre-resolved call-scoped per-token USD pricing)

[OUTPUT]
- ProgressCalculator: Custom progress calculator protocol.
- ModelResolver: Model name resolver protocol.
- AgentFactory: Agent construction factory protocol.
- SubagentConfig: Declarative subagent configuration (including optional pre-resolved ``pricing_override``).
- SubagentCatalog: Subagent config resolution protocol.

[POS]
Configuration and protocol half of subagent types, split out of ``types.py`` to keep each
module cohesive and re-exported verbatim by ``agent.sub_agents.types``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar, Literal, Protocol

from myrm_agent_harness.agent.sub_agents.budget_scaling.types import DEFAULT_MAX_CHILDREN_PER_AGENT
from myrm_agent_harness.core.config.model_identity import ModelPricing

if TYPE_CHECKING:
    from myrm_agent_harness.agent.sub_agents.types import (
        CancellationStrategy,
        ControlScope,
        DelegateRole,
        MemoryIsolationPolicy,
        WorkspacePolicy,
    )


def _default_cancellation_strategy() -> CancellationStrategy:
    from myrm_agent_harness.agent.sub_agents.types import CancellationStrategy

    return CancellationStrategy.GRACEFUL


def _default_memory_isolation() -> MemoryIsolationPolicy:
    from myrm_agent_harness.agent.sub_agents.types import MemoryIsolationPolicy

    return MemoryIsolationPolicy.EPHEMERAL_SESSION


def _default_control_scope() -> ControlScope:
    from myrm_agent_harness.agent.sub_agents.types import ControlScope

    return ControlScope.LEAF


def _default_delegation_role() -> DelegateRole:
    from myrm_agent_harness.agent.sub_agents.types import DelegateRole

    return DelegateRole.LEAF


def _default_workspace_policy() -> WorkspacePolicy:
    from myrm_agent_harness.agent.sub_agents.types import WorkspacePolicy

    return WorkspacePolicy.INHERIT


class ProgressCalculator(Protocol):
    """Protocol for custom progress calculation in subagents.

    Allows business layer to inject custom progress calculation logic.
    """

    def calculate_progress(
        self,
        current_tokens: int,
        budget_tokens: int | None,
        tool_count: int,
        elapsed_seconds: float,
    ) -> dict[str, object]:
        """Calculate custom progress data."""
        ...


class ModelResolver(Protocol):
    """Protocol for resolving a model name string to a BaseChatModel instance."""

    async def resolve(
        self,
        model_name: str,
        complexity_tier: str | None = None,
        task_description: str | None = None,
    ) -> object:
        """Resolve a model name to a BaseChatModel instance."""
        ...


class AgentFactory(Protocol):
    """Protocol for building fully-configured child agents."""

    async def build(
        self,
        config: SubagentConfig,
        tools: list[object],
        task_description: str,
        parent_agent: object,
        current_depth: int,
        complexity_tier: str | None = None,
    ) -> object:
        """Build a fully-configured agent instance."""
        ...


@dataclass(frozen=True, slots=True)
class SubagentConfig:
    """Declarative subagent configuration.

    Tool safety: 4-layer isolation
      Layer 0 (type admission): allowed_types on create_delegate_task_tool restricts spawnable agent types
      Layer 1 (global blacklist): _SUBAGENT_DEFAULT_BLACKLIST
      Layer 2 (per-config): tools (allowlist) + disallowed_tools (blocklist) from this config
      Layer 3 (parent constraint): child ⊆ parent intersection (enforced by SubagentManager._filter_tools)

    Model resolution (3-level chain):
      1. llm (pre-built instance, highest priority)
      2. model (string name, resolved via LLMManager by business layer)
      3. parent LLM (inherited from parent agent, default)
    """

    system_prompt: str
    tools: tuple[str, ...] | None = None  # None inherits all parent tools; () grants none. Test with "is None".
    disallowed_tools: frozenset[str] = field(default_factory=frozenset)
    description: str = ""
    display_name: str = ""
    theme_color: str = ""
    model: str | None = None
    pricing_override: ModelPricing | None = None
    """Optional pre-resolved per-token USD pricing for ``model`` (attached by host catalog without leaking provider dicts)."""
    llm: object | None = field(default=None, repr=False)
    timeout_seconds: int | None = None
    max_turns: int = 250
    max_retries: int = 3
    retry_backoff_seconds: float = 2.0
    max_spawn_depth: int = 0
    budget_tokens: int | None = None
    max_cost_usd: float | None = None
    max_result_tokens: int | None = None
    max_children_per_agent: int = DEFAULT_MAX_CHILDREN_PER_AGENT
    max_descendants_per_run: int = 50
    max_batch_size: int = 10
    auto_vault_threshold: int | None = 8000
    max_error_chars: int = 2000
    progress_calculator: ProgressCalculator | None = None
    cancellation_strategy: CancellationStrategy = field(default_factory=_default_cancellation_strategy)
    graceful_cancel_timeout_seconds: float = 5.0
    memory_isolation: MemoryIsolationPolicy = field(default_factory=_default_memory_isolation)
    control_scope: ControlScope = field(default_factory=_default_control_scope)
    delegation_role: DelegateRole = field(default_factory=_default_delegation_role)
    workspace_policy: WorkspacePolicy = field(default_factory=_default_workspace_policy)
    context_mode: Literal["isolated", "fork"] = "isolated"
    max_fork_tokens: int | None = None
    model_resolver: ModelResolver | None = field(default=None, repr=False)
    agent_factory: AgentFactory | None = field(default=None, repr=False)
    stale_after_seconds: int = 300
    in_tool_stale_multiplier: int = 4
    stale_auto_cancel: bool = False
    delegation_catalog: SubagentCatalog | None = field(default=None, repr=False)
    delegation_allowed_types: frozenset[str] | None = field(default=None, repr=False)
    is_advisory: bool = False
    advisory_schema: dict[str, object] | None = field(default=None, repr=False)

    _MIN_TIMEOUT_SECONDS: ClassVar[int] = 30

    def __post_init__(self) -> None:
        ts = self.timeout_seconds
        if ts is not None:
            if ts <= 0:
                object.__setattr__(self, "timeout_seconds", None)
            else:
                object.__setattr__(self, "timeout_seconds", max(self._MIN_TIMEOUT_SECONDS, ts))


class SubagentCatalog(Protocol):
    """Protocol for resolving subagent configurations."""

    async def resolve(self, type_id: str) -> SubagentConfig | None:
        """Resolve a subagent configuration by its type ID or agent ID."""
        ...

    async def list_available(self) -> list[str]:
        """List all available subagent type IDs."""
        ...


__all__ = [
    "AgentFactory",
    "ModelResolver",
    "ProgressCalculator",
    "SubagentCatalog",
    "SubagentConfig",
]
