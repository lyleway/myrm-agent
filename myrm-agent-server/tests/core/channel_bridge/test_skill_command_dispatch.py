"""A skill-bound slash command, from the router's command step to the query the agent reads.

The router (``AgentRouter._claim_command``: registry lookup, then dispatch), the channel skill handler, the real skill
service on a scratch storage and the executor's query builder are real. The bus and the session gate are recorders:
the chat platform and the agent turn lie on the far side of them.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.agent.skill_agent.skill_reference import parse_use_tag, resolve_skill_reference

from app.channels.i18n import get_text
from app.channels.routing.command_defs import CommandDef, CommandKind
from app.channels.routing.router import AgentRouter
from app.channels.types import InboundMessage, OutboundMessage
from app.core.channel_bridge.agent_executor.helpers import build_channel_inbound_query
from app.core.channel_bridge.skill_command_handler import ChannelSkillCommandHandler
from app.core.skills.models import Skill
from app.core.skills.runtime_metadata import skill_to_runtime_metadata
from app.core.skills.store.service import SkillsService

_WAIT_SECONDS = 5.0


class _Outcome:
    """What the router did with a command: the turn it started and the messages it sent to the chat."""

    def __init__(self) -> None:
        self.turns: list[InboundMessage] = []
        self.replies: list[OutboundMessage] = []
        self.settled = asyncio.Event()

    def submit(self, msg: InboundMessage) -> None:
        self.turns.append(msg)
        self.settled.set()

    async def publish_outbound(self, msg: OutboundMessage) -> None:
        self.replies.append(msg)
        self.settled.set()


def _router(
    monkeypatch: pytest.MonkeyPatch,
    handler: ChannelSkillCommandHandler | None,
    *commands: CommandDef,
) -> tuple[AgentRouter, _Outcome]:
    outcome = _Outcome()
    bus = MagicMock()
    bus.publish_outbound = outcome.publish_outbound
    router = AgentRouter(bus, MagicMock(), MagicMock(), skill_command_handler=handler, extra_commands=commands)
    monkeypatch.setattr(router._gate, "submit", outcome.submit)
    return router, outcome


async def _run_command(router: AgentRouter, outcome: _Outcome, msg: InboundMessage) -> bool:
    """Feed one message to the router's command step and wait until the router has answered or started the turn."""
    claimed = await router._claim_command(msg)
    await asyncio.wait_for(outcome.settled.wait(), timeout=_WAIT_SECONDS)
    return claimed


def _skill_command(*skill_ids: str) -> CommandDef:
    return CommandDef(
        name="probe",
        description="Run the probe skill",
        kind=CommandKind.SKILL,
        skill_ids=skill_ids,
        parse_args=True,
        args_pattern="[task]",
    )


def _message(content: str, *, metadata: dict[str, object] | None = None) -> InboundMessage:
    return InboundMessage(channel="test", sender_id="u1", chat_id="c1", content=content, metadata=metadata or {})


class TestBuiltinSkillCommand:
    """The commands the router ships bound to a prebuilt skill: each names a skill the service can load."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("text", "skill_id", "expected"),
        [
            ("/memo Q3 sync: ship on Friday", "voice-memo-synthesizer", "Q3 sync: ship on Friday"),
            ("/review-week last week", "voice-corpus-review", "last week"),
        ],
    )
    async def test_command_starts_a_turn_that_names_its_prebuilt_skill_once_the_skill_is_enabled(
        self, monkeypatch: pytest.MonkeyPatch, service: SkillsService, text: str, skill_id: str, expected: str
    ) -> None:
        router, outcome = _router(monkeypatch, ChannelSkillCommandHandler(service))
        config = await service.user_config.get_config()
        config.enabled_prebuilt_ids = [*config.enabled_prebuilt_ids, skill_id]
        await service.user_config.save_config(config)

        with patch("app.core.skills.store.reader.list_local_skills", AsyncMock(return_value=[])):
            claimed = await _run_command(router, outcome, _message(text))

        assert claimed is True
        assert outcome.replies == []
        assert [turn.content for turn in outcome.turns] == [f"[use {skill_id}] {expected}"]


class TestBoundSkillCommand:
    @pytest.mark.asyncio
    async def test_enabled_skill_runs_as_the_senders_turn_and_the_agent_query_keeps_the_tag_first(
        self, monkeypatch: pytest.MonkeyPatch, service: SkillsService, local_skill: Skill
    ) -> None:
        router, outcome = _router(monkeypatch, ChannelSkillCommandHandler(service), _skill_command(local_skill.id))
        config = await service.user_config.get_config()
        config.enabled_local_skill_ids = [local_skill.id]
        await service.user_config.save_config(config)

        with patch("app.core.skills.store.reader.list_local_skills", AsyncMock(return_value=[local_skill])):
            claimed = await _run_command(router, outcome, _message("/probe summarize the inbox"))

        assert claimed is True
        assert outcome.replies == []
        assert len(outcome.turns) == 1
        turn = outcome.turns[0]
        assert (turn.channel, turn.sender_id, turn.chat_id) == ("test", "u1", "c1")
        assert turn.content == "[use probe-local] summarize the inbox"

        query = build_channel_inbound_query(turn)
        assert isinstance(query, str)
        invocation = parse_use_tag(query)
        assert invocation is not None
        assert invocation.text.endswith("summarize the inbox")
        runtime_skill = resolve_skill_reference(invocation.references[0], [skill_to_runtime_metadata(local_skill)])
        assert runtime_skill is not None
        assert runtime_skill.storage_skill_id == local_skill.id

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("locale", "fragment"), [("en", "Failed to load skill"), ("zh-CN", "无法加载")])
    async def test_disabled_skill_is_answered_in_the_senders_language_and_starts_no_turn(
        self,
        monkeypatch: pytest.MonkeyPatch,
        service: SkillsService,
        local_skill: Skill,
        locale: str,
        fragment: str,
    ) -> None:
        router, outcome = _router(monkeypatch, ChannelSkillCommandHandler(service), _skill_command(local_skill.id))
        msg = _message("/probe summarize the inbox", metadata={"locale": locale})

        with patch("app.core.skills.store.reader.list_local_skills", AsyncMock(return_value=[local_skill])):
            claimed = await _run_command(router, outcome, msg)

        assert claimed is True
        assert outcome.turns == []
        assert len(outcome.replies) == 1
        reply = outcome.replies[0]
        assert (reply.channel, reply.recipient_id) == ("test", "c1")
        assert reply.content == get_text(msg, "skill_load_failed", cmd="probe")
        assert fragment in reply.content

    @pytest.mark.asyncio
    async def test_command_without_a_skill_handler_is_answered_as_not_configured(self, monkeypatch: pytest.MonkeyPatch) -> None:
        router, outcome = _router(monkeypatch, None, _skill_command("local::0123456789abcdef"))
        msg = _message("/probe summarize the inbox")

        claimed = await _run_command(router, outcome, msg)

        assert claimed is True
        assert outcome.turns == []
        assert [reply.content for reply in outcome.replies] == [get_text(msg, "skill_not_configured", cmd="probe")]
