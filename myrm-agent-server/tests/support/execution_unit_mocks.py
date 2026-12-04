"""Typed access to the mock an execution unit is built around, and the mock of an agent that runs nothing."""

from __future__ import annotations

from typing import cast
from unittest.mock import AsyncMock, MagicMock

from app.services.agent.execution_cache.types import BuiltExecutionUnit


def idle_skill_agent() -> MagicMock:
    """A skill agent that has no executor, starts no subagent and has a ``close`` that can be awaited."""
    skill_agent = MagicMock(executor=None)
    skill_agent.has_running_children.return_value = False
    skill_agent.close = AsyncMock()
    return skill_agent


def idle_unit() -> BuiltExecutionUnit:
    """A unit around ``idle_skill_agent()``."""
    return BuiltExecutionUnit(skill_agent=idle_skill_agent())


def set_running_children(unit: BuiltExecutionUnit, running: bool) -> None:
    """Make the agent of a unit built from ``idle_skill_agent()`` report whether a subagent it started still runs."""
    cast(MagicMock, unit.skill_agent.has_running_children).return_value = running


def agent_close(unit: BuiltExecutionUnit) -> AsyncMock:
    """The ``close`` of a unit whose agent is a mock with an ``AsyncMock`` close, for ``assert_awaited_*`` checks."""
    return cast(AsyncMock, unit.skill_agent.close)
