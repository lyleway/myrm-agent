"""A stand-in pool for tests of the delegation tool: it knows the configured agents and records cancellation."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from myrm_agent_harness.toolkits.acp.types import RuntimeConfig


def make_pool(backends: dict[str, RuntimeConfig] | None = None) -> MagicMock:
    pool = MagicMock()
    configs = backends or {}
    pool.available_backends = list(configs.keys())
    pool.get_config = MagicMock(side_effect=lambda name: configs.get(name))
    pool.cancel = AsyncMock()
    return pool


def config(desc: str = "", max_turns: int = 25, command: str = "claude") -> RuntimeConfig:
    return RuntimeConfig(backend_type="cli", command=command, description=desc, max_turns=max_turns)
