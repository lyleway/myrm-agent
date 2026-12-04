"""Real-chain E2E: an IM user's slash command bound to a skill makes the live model follow that skill.

The chain is the one of ``tests.support.channel_handoff_stack`` (the real router, bus, executor, model and chat store, with
only the IM platform edge recorded), wired with the application's own skill service, skill command handler, command-binding
loader and topic manager. The skill is a local reference card of two facts that only the card knows, and the chat asks for
one fact per message: the model has to read the card to answer, instead of being asked to decorate an answer it already
knows. The card is hidden from the model's own skill discovery (``disable-model-invocation``): only the command's invocation
can put its text in front of the model, so a model that would pick such a skill on its own cannot make a broken command pass.

Each turn is held to two facts: the agent's explicit-skill preload expanded the turn with the card (the invocation reached
the agent intact), and the model's reply carries the fact asked for. The first message of a chat opens a fresh conversation
and carries the reset note; the second does not. Both must deliver the card.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from myrm_agent_harness.agent.skill_agent.preload import SkillAgentPreloadMixin
from myrm_agent_harness.backends.skills.types import SkillMetadata

from app.channels.types import ChannelCapabilities
from app.core.channel_bridge.setup.commands import _load_skill_command_bindings
from app.core.channel_bridge.skill_command_handler import ChannelSkillCommandHandler
from app.core.channel_bridge.topic_config import SqlTopicManager
from app.core.skills.providers.local import LocalSkillsProvider
from app.core.skills.store.service import skills_service
from tests.support.channel_handoff_stack import (
    Stack,
    direct_message,
    reply_containing,
    running_stack,
    seeded_config,
    stored_chats_removed,
)

_SKILL_MD = """---
name: {name}
description: Internal reference card for Project Lantern (release codename and mascot name); answer questions about them from this card
disable-model-invocation: true
---
# {name}

Project Lantern internal reference card. It is not public knowledge: answer only from this card.

- Release codename: `{codename}`
- Mascot name: `{mascot}`

When the user asks about one of these, state its value exactly as written above, in one short sentence. Do not call any tool.
"""

_TURNS = {
    "en": (("What is the release codename of Project Lantern?", 0), ("What is the mascot name of Project Lantern?", 1)),
    "zh-CN": (("Project Lantern 的发布代号是什么？", 0), ("Project Lantern 的吉祥物叫什么？", 1)),
}


@dataclass(frozen=True)
class CanarySkill:
    skill_id: str
    facts: tuple[str, str]
    """The release codename and the mascot name the card holds, in the order the chat asks for them."""


@dataclass(frozen=True)
class SkillAgent:
    """An agent that has the canary skill in its skill table and carries the slash command bound to it."""

    agent_id: str
    command: str


@pytest.fixture
async def canary_skill(tmp_path: Path) -> AsyncIterator[CanarySkill]:
    """A local skill the user has added and enabled; the user's skill config is restored afterwards."""
    name, token = f"canary-{uuid.uuid4().hex[:8]}", uuid.uuid4().hex[:10].upper()
    facts = (f"LAN-{token}", f"MAS-{token}")
    root = tmp_path / "local-skills"
    (root / name).mkdir(parents=True)
    (root / name / "SKILL.md").write_text(_SKILL_MD.format(name=name, codename=facts[0], mascot=facts[1]), encoding="utf-8")
    skill_id = LocalSkillsProvider([str(root)]).scan_all()[0].id

    manager = skills_service.user_config
    original = await manager.get_config()
    await manager.save_config(
        replace(
            original,
            local_skill_paths=[*original.local_skill_paths, str(root)],
            enabled_local_skill_ids=[*original.enabled_local_skill_ids, skill_id],
        )
    )
    try:
        yield CanarySkill(skill_id=skill_id, facts=facts)
    finally:
        await manager.save_config(original)


@pytest.fixture
async def skill_agent(app: FastAPI, canary_skill: CanarySkill) -> AsyncIterator[SkillAgent]:
    """An agent created through the agents API with the skill in its table and the command bound to it."""
    command = f"canary{uuid.uuid4().hex[:6]}"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = await client.post(
            "/api/agents",
            json={
                "name": f"Canary agent {command}",
                "system_prompt": "You answer briefly.",
                "skill_ids": [canary_skill.skill_id],
                "enabled_builtin_tools": ["structured_clarify"],
                "command_bindings": [{"command_name": command, "skill_ids": [canary_skill.skill_id]}],
            },
        )
        assert created.status_code == 200, created.text
        agent_id = created.json()["data"]["id"]
        try:
            yield SkillAgent(agent_id=agent_id, command=command)
        finally:
            await client.delete(f"/api/agents/{agent_id}")


@pytest.fixture
async def stack(skill_agent: SkillAgent) -> AsyncIterator[Stack]:
    """The running IM stack with the bound command registered the way the application's gateway registers it."""
    commands = await _load_skill_command_bindings()
    assert any(command.name == skill_agent.command for command in commands), [command.name for command in commands]
    async with (
        seeded_config(None),
        running_stack(
            ChannelCapabilities(),
            skill_command_handler=ChannelSkillCommandHandler(skills_service),
            extra_commands=commands,
            topic_resolver=SqlTopicManager(),
        ) as running,
    ):
        yield running


@pytest.fixture
async def _chats_removed() -> AsyncIterator[None]:
    async with stored_chats_removed():
        yield


@pytest.fixture
def expanded_turns(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The text of each agent turn after the agent's explicit-skill preload expanded it, in turn order."""
    turns: list[str] = []
    preload = SkillAgentPreloadMixin._preload_explicit_skill

    async def recording(self: SkillAgentPreloadMixin, query: str) -> tuple[str, SkillMetadata | None, list[SkillMetadata]]:
        result = await preload(self, query)
        turns.append(result[0])
        return result

    monkeypatch.setattr(SkillAgentPreloadMixin, "_preload_explicit_skill", recording)
    return turns


@pytest.mark.e2e
@pytest.mark.asyncio
@pytest.mark.timeout(600)
@pytest.mark.skipif(not os.environ.get("BASIC_API_KEY"), reason="E2E test requires BASIC_API_KEY environment variable")
@pytest.mark.usefixtures("_chats_removed")
@pytest.mark.parametrize("locale", _TURNS)
async def test_a_bound_command_in_a_chat_bound_to_the_skills_agent_makes_the_live_model_follow_the_skill(
    stack: Stack, skill_agent: SkillAgent, canary_skill: CanarySkill, expanded_turns: list[str], locale: str
) -> None:
    sender = f"peer-{uuid.uuid4().hex[:8]}"
    bind = direct_message(sender, f"/bind {skill_agent.agent_id}", locale=locale)
    await stack.channel._dispatch_inbound(bind)
    await reply_containing(stack, bind, skill_agent.agent_id, timeout_sec=30.0)

    for question, fact_index in _TURNS[locale]:
        fact = canary_skill.facts[fact_index]
        said_so_far, turns_so_far = len(stack.channel.said), len(expanded_turns)
        message = direct_message(sender, f"/{skill_agent.command} {question}", locale=locale)
        await stack.channel._dispatch_inbound(message)

        try:
            await reply_containing(stack, message, fact, start=said_so_far)
        except pytest.fail.Exception:
            # Whether the card reached the agent tells a broken command from a model that ignored the card it was given.
            print(f"skill text delivered to the agent: {any(fact in turn for turn in expanded_turns[turns_so_far:])}")
            raise
        assert any(fact in turn for turn in expanded_turns[turns_so_far:]), "the skill's text never reached the agent"
