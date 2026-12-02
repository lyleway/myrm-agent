"""``factory/skills.py``: the skill state an agent runs with.

[INPUT]
- app.ai_agents.general_agent.factory.skills (POS: second assembly phase, resolves skill visibility and default instances)

[OUTPUT]
- What ``resolve_skill_state`` returns (the state manager and each skill's default instance, keyed by the names the
  backend lists) and that a failure costs the instances, never the agent.

[POS]
Pins the state resolution the builder used to run inline: which manager survives which failure.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.ai_agents.general_agent.factory.skills import SkillState, resolve_skill_state

if TYPE_CHECKING:
    from app.ai_agents.general_agent.agent import GeneralAgent

STATE = "app.core.skills.state_manager_instance.get_state_manager"
BINDINGS = "app.services.agent.skill_instance_resolver.resolve_runtime_skill_instance_bindings"
FACTORY_LOGGER = "app.ai_agents.general_agent.factory.skills"
SKILL_CONFIGS = {"alpha": {"instance_name": "work"}}


def _wrapper() -> SimpleNamespace:
    return SimpleNamespace(skill_configs=SKILL_CONFIGS)


def _backend(*skills: SimpleNamespace) -> MagicMock:
    backend = MagicMock(name="skill_backend")
    backend.list_skills = AsyncMock(return_value=list(skills))
    return backend


async def _resolve(backend: MagicMock | None, runtime_skill_ids: list[str] | None = None) -> SkillState:
    return await resolve_skill_state(cast("GeneralAgent", _wrapper()), backend, runtime_skill_ids or ["alpha"])


@pytest.mark.asyncio
async def test_the_default_instances_are_resolved_against_every_name_the_backend_lists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = MagicMock(name="state_manager")
    bindings = MagicMock(return_value={"alpha": "work"})
    monkeypatch.setattr(STATE, MagicMock(return_value=manager))
    monkeypatch.setattr(BINDINGS, bindings)
    backend = _backend(
        SimpleNamespace(name="alpha", storage_skill_id="storage-1"),
        SimpleNamespace(name="beta", storage_skill_id=None),
    )

    state = await _resolve(backend, ["alpha", "beta"])

    assert state == SkillState(manager, {"alpha": "work"})
    bindings.assert_called_once_with(
        runtime_skill_ids=["alpha", "beta"],
        skill_configs=SKILL_CONFIGS,
        skill_id_to_name={"alpha": "alpha", "storage-1": "alpha", "beta": "beta"},
        state_manager=manager,
    )


@pytest.mark.asyncio
async def test_without_a_skill_backend_nothing_is_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = MagicMock(name="state_manager")
    bindings = MagicMock()
    monkeypatch.setattr(STATE, MagicMock(return_value=manager))
    monkeypatch.setattr(BINDINGS, bindings)

    assert await _resolve(None) == SkillState(manager, {})

    bindings.assert_not_called()


@pytest.mark.asyncio
async def test_without_a_state_manager_the_skills_are_not_even_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    bindings = MagicMock()
    monkeypatch.setattr(STATE, MagicMock(return_value=None))
    monkeypatch.setattr(BINDINGS, bindings)
    backend = _backend(SimpleNamespace(name="alpha", storage_skill_id=None))

    assert await _resolve(backend) == SkillState(None, {})

    backend.list_skills.assert_not_called()
    bindings.assert_not_called()


@pytest.mark.asyncio
async def test_a_manager_that_cannot_be_fetched_leaves_neither_manager_nor_bindings(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(STATE, MagicMock(side_effect=RuntimeError("state store closed")))

    with caplog.at_level(logging.WARNING, logger=FACTORY_LOGGER):
        state = await _resolve(_backend())

    assert state == SkillState(None, {})
    assert "state store closed" in caplog.text


@pytest.mark.asyncio
async def test_a_failing_skill_listing_keeps_the_manager_and_leaves_no_bindings(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    manager = MagicMock(name="state_manager")
    monkeypatch.setattr(STATE, MagicMock(return_value=manager))
    monkeypatch.setattr(BINDINGS, MagicMock())
    backend = _backend()
    backend.list_skills.side_effect = OSError("skill store offline")

    with caplog.at_level(logging.WARNING, logger=FACTORY_LOGGER):
        state = await _resolve(backend)

    assert state.state_manager is manager
    assert state.default_skill_instances == {}
    assert "skill store offline" in caplog.text
