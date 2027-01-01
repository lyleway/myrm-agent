"""Subagent turn-budget upgrade package.

[INPUT]
- migrator
- types

[OUTPUT]
- (模块级副作用与注册)

[POS]
Subagent turn-budget upgrade package.

"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.sub_agents.budget_scaling.migrator import ConfigUpgradeMigrator
    from myrm_agent_harness.agent.sub_agents.budget_scaling.types import (
        DEFAULT_MAX_CHILDREN_PER_AGENT,
        DEFAULT_MAX_DESCENDANTS_PER_RUN,
        DEFAULT_SCALED_MAX_TURNS,
        LEGACY_DEFAULT_MAX_TURNS,
        ConfigMigrationResult,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "ConfigMigrationResult": ("myrm_agent_harness.agent.sub_agents.budget_scaling.types", "ConfigMigrationResult"),
    "ConfigUpgradeMigrator": ("myrm_agent_harness.agent.sub_agents.budget_scaling.migrator", "ConfigUpgradeMigrator"),
    "DEFAULT_MAX_CHILDREN_PER_AGENT": ("myrm_agent_harness.agent.sub_agents.budget_scaling.types", "DEFAULT_MAX_CHILDREN_PER_AGENT"),
    "DEFAULT_MAX_DESCENDANTS_PER_RUN": ("myrm_agent_harness.agent.sub_agents.budget_scaling.types", "DEFAULT_MAX_DESCENDANTS_PER_RUN"),
    "DEFAULT_SCALED_MAX_TURNS": ("myrm_agent_harness.agent.sub_agents.budget_scaling.types", "DEFAULT_SCALED_MAX_TURNS"),
    "LEGACY_DEFAULT_MAX_TURNS": ("myrm_agent_harness.agent.sub_agents.budget_scaling.types", "LEGACY_DEFAULT_MAX_TURNS"),
}

__all__ = [
    "ConfigMigrationResult",
    "ConfigUpgradeMigrator",
    "DEFAULT_MAX_CHILDREN_PER_AGENT",
    "DEFAULT_MAX_DESCENDANTS_PER_RUN",
    "DEFAULT_SCALED_MAX_TURNS",
    "LEGACY_DEFAULT_MAX_TURNS",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
