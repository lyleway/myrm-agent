"""A command binding saved in an agent's settings reaches the running IM router without a restart.

Real here: the agent service (create, update and delete reach the live registry the way the settings API does), the profile
mutation hook, the binding loader, the gateway's registry swap, the router's command registry and the database. The router
is the gateway's router for the length of a test; its bus and executor are stubs, because no platform and no turn lie on
this path.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest

from app.channels.routing.command_defs import CommandKind
from app.channels.routing.command_registry import ResolvedCommand
from app.channels.routing.router import AgentRouter
from app.core.channel_bridge import channel_gateway, setup
from app.database.dto.agent import AgentCreate, AgentUpdate
from app.database.dto.agent_config import CommandBindingConfig
from app.services.agent.agent_service import AgentService


class _Reloads:
    """The registry reloads that agent changes scheduled in the background, so a test can wait for them to finish."""

    def __init__(self) -> None:
        self.started: list[asyncio.Task[None]] = []

    async def settled(self) -> None:
        await asyncio.sleep(0)  # a reload scheduled by the last change starts at the next loop iteration
        await asyncio.gather(*self.started)


@pytest.fixture
def reloads(monkeypatch: pytest.MonkeyPatch) -> _Reloads:
    tracker = _Reloads()
    real_reload = setup.reload_skill_command_bindings

    async def tracked_reload() -> None:
        task = asyncio.current_task()
        assert task is not None
        tracker.started.append(task)
        await real_reload()

    monkeypatch.setattr(setup, "reload_skill_command_bindings", tracked_reload)
    return tracker


@pytest.fixture
def router(monkeypatch: pytest.MonkeyPatch) -> AgentRouter:
    live = AgentRouter(MagicMock(), MagicMock(), MagicMock())
    monkeypatch.setattr(channel_gateway, "_router", live)
    return live


@pytest.fixture
async def agent_ids(router: AgentRouter, reloads: _Reloads) -> AsyncIterator[list[str]]:
    """The agents a test created; each is deleted afterwards."""
    created: list[str] = []
    yield created
    for agent_id in created:
        await AgentService.delete_agent(agent_id)
    await reloads.settled()


def _binding(command: str, *skill_ids: str, aliases: tuple[str, ...] = ()) -> CommandBindingConfig:
    return CommandBindingConfig(command_name=command, skill_ids=list(skill_ids), aliases=list(aliases))


async def _create_agent(agent_ids: list[str], reloads: _Reloads, *bindings: CommandBindingConfig) -> str:
    created = await AgentService.create_agent(
        AgentCreate(name=f"Binding carrier {uuid.uuid4().hex[:8]}", command_bindings=list(bindings))
    )
    agent_ids.append(created.id)
    await reloads.settled()
    return created.id


def _resolve(router: AgentRouter, command: str, args: str = "some text") -> ResolvedCommand | None:
    return router._registry.resolve(f"/{command} {args}")


async def test_a_saved_binding_is_live_in_the_router_until_the_binding_or_its_agent_is_removed(
    router: AgentRouter, reloads: _Reloads, agent_ids: list[str]
) -> None:
    daily, weekly = f"daily{uuid.uuid4().hex[:6]}", f"weekly{uuid.uuid4().hex[:6]}"
    assert _resolve(router, daily) is None

    agent_id = await _create_agent(agent_ids, reloads, _binding(daily, "skill-a", "skill-b", aliases=("dly",)))
    resolved = _resolve(router, daily)
    assert resolved is not None
    assert (resolved.command_def.kind, resolved.command_def.skill_ids, resolved.raw_args) == (
        CommandKind.SKILL,
        ("skill-a", "skill-b"),
        "some text",
    )
    assert _resolve(router, "dly") == resolved

    await AgentService.update_agent(agent_id, AgentUpdate(command_bindings=[_binding(weekly, "skill-c")]))
    await reloads.settled()
    assert _resolve(router, daily) is None
    assert _resolve(router, "dly") is None
    renamed = _resolve(router, weekly)
    assert renamed is not None
    assert renamed.command_def.skill_ids == ("skill-c",)

    assert await AgentService.delete_agent(agent_id)
    agent_ids.remove(agent_id)
    await reloads.settled()
    assert _resolve(router, weekly) is None


async def test_a_binding_named_like_a_system_command_is_skipped_and_the_other_bindings_still_register(
    router: AgentRouter, reloads: _Reloads, agent_ids: list[str]
) -> None:
    good = f"good{uuid.uuid4().hex[:6]}"

    await _create_agent(agent_ids, reloads, _binding("new", "skill-x"), _binding(good, "skill-y"))

    system = _resolve(router, "new", args="")  # /new takes no arguments
    assert system is not None
    assert system.command_def.kind is CommandKind.SYSTEM
    registered = _resolve(router, good)
    assert registered is not None
    assert registered.command_def.skill_ids == ("skill-y",)
