"""A paired member's daily quota holds on the real ledger, end to end through both resolvers.

``PolicyResolver`` runs on a file database with the production transaction policy and the real ``SqlPairingStore``;
only the quota reply is a stub. The resolver writes each ledger row in a background task, so every resolution waits
for the writes it started before the next one begins: the quota counts rows that exist.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from pathlib import Path
from typing import TypeVar
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select

from app.channels.protocols.pairing import DmPolicy, GroupPolicy, PairingRole, PairingStatus
from app.channels.routing.policy_resolver import PolicyResolver
from app.channels.types import InboundMessage
from app.core.channel_bridge.pairing_store import SqlPairingStore
from app.database.connection import get_session
from app.database.models.channel_message import ChannelMessageModel
from app.database.repositories.channel_message_repo import ChannelMessageRepository
from tests.support.policy_sqlite import policy_database

_T = TypeVar("_T")

_CHANNEL = "feishu"
_SENDER = "user123"
_GROUP = "group_1"
_MEMBER_USER_ID = f"paired_member_{_CHANNEL}_{_SENDER}"
_DAILY_QUOTA = 2


def _dm(message_id: str, content: str | None = None) -> InboundMessage:
    return InboundMessage(
        channel=_CHANNEL,
        sender_id=_SENDER,
        sender_name="Alice",
        content=content or f"hello {message_id}",
        chat_id=f"dm_{_SENDER}",
        message_id=message_id,
    )


def _group(message_id: str, content: str) -> InboundMessage:
    return InboundMessage(
        channel=_CHANNEL,
        sender_id=_SENDER,
        sender_name="Alice",
        content=content,
        chat_id=_GROUP,
        message_id=message_id,
        is_group=True,
    )


async def _usage_today() -> int:
    async with get_session() as session:
        return await ChannelMessageRepository.get_daily_trigger_count(session, _CHANNEL, _SENDER)


async def _ledger() -> dict[str, bool]:
    """Each ledger row of the sender, by content, mapped to its ``is_command`` flag."""
    async with get_session() as session:
        rows = await session.execute(select(ChannelMessageModel).where(ChannelMessageModel.sender_id == _SENDER))
        return {row.content: row.is_command for row in rows.scalars()}


async def _settled(resolution: Awaitable[_T]) -> _T:
    """Await one resolution, then wait for the ledger writes that it started."""
    before = asyncio.all_tasks()
    result = await resolution
    await asyncio.gather(*(asyncio.all_tasks() - before))
    return result


async def _group_user(resolver: PolicyResolver, msg: InboundMessage) -> str | None:
    resolved = await _settled(resolver.resolve_group_user(msg))
    return resolved[0] if resolved else None


async def _member_resolver() -> tuple[PolicyResolver, MagicMock]:
    pairing = SqlPairingStore()
    await pairing.bind(
        _CHANNEL,
        _SENDER,
        role=PairingRole.MEMBER,
        status=PairingStatus.ACTIVE,
        daily_quota=_DAILY_QUOTA,
    )
    policy = MagicMock()
    policy.get_dm_policy = AsyncMock(return_value=DmPolicy.PAIRING)
    policy.get_default_user_id = AsyncMock(return_value="sandbox")
    fx = MagicMock()
    fx.send_quota_exceeded_reply = AsyncMock()
    resolver = PolicyResolver(
        pairing=pairing,
        policy=policy,
        context_buffer=MagicMock(),
        fx=fx,
        get_channel=lambda _channel: None,
    )
    return resolver, fx


@pytest.mark.asyncio
async def test_member_is_turned_away_at_the_daily_quota_with_the_quota_reply(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with policy_database(tmp_path / "ledger.db", monkeypatch):
        resolver, fx = await _member_resolver()
        for n in range(_DAILY_QUOTA):
            assert await _settled(resolver.resolve_dm_user(_dm(f"m{n}"))) == _MEMBER_USER_ID
        assert await _usage_today() == _DAILY_QUOTA

        assert await _settled(resolver.resolve_dm_user(_dm("over-quota"))) is None
        fx.send_quota_exceeded_reply.assert_awaited_once()
        assert await _usage_today() == _DAILY_QUOTA


@pytest.mark.asyncio
async def test_diagnostic_commands_are_kept_but_take_no_slot_in_a_dm(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with policy_database(tmp_path / "ledger.db", monkeypatch):
        resolver, fx = await _member_resolver()
        assert await _settled(resolver.resolve_dm_user(_dm("m0"))) == _MEMBER_USER_ID
        assert await _settled(resolver.resolve_dm_user(_dm("q0", "/quota"))) == _MEMBER_USER_ID
        assert await _usage_today() == 1
        assert await _ledger() == {"hello m0": False, "/quota": True}

        assert await _settled(resolver.resolve_dm_user(_dm("m1"))) == _MEMBER_USER_ID
        assert await _settled(resolver.resolve_dm_user(_dm("s0", "/status"))) == _MEMBER_USER_ID
        assert await _usage_today() == _DAILY_QUOTA
        assert await _ledger() == {"hello m0": False, "/quota": True, "hello m1": False, "/status": True}
        fx.send_quota_exceeded_reply.assert_not_awaited()


@pytest.mark.asyncio
async def test_group_commands_are_kept_but_take_no_slot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with policy_database(tmp_path / "ledger.db", monkeypatch):
        resolver, fx = await _member_resolver()
        resolver._get_group_policy = AsyncMock(return_value=GroupPolicy.OPEN)
        resolver._get_enabled_groups = AsyncMock(return_value={_GROUP})
        resolver._should_respond_in_group = AsyncMock(side_effect=lambda msg: (True, msg.content))
        resolver._context_buffer.drain_async = AsyncMock(return_value=[])
        for n in range(_DAILY_QUOTA):
            assert await _group_user(resolver, _group(f"g{n}", f"hello {n}")) == _MEMBER_USER_ID
        assert await _usage_today() == _DAILY_QUOTA

        assert await _group_user(resolver, _group("gq", "/quota")) == _MEMBER_USER_ID
        assert await _usage_today() == _DAILY_QUOTA

        resolver._should_respond_in_group = AsyncMock(return_value=(True, "___MUTE_CONFIRMED___"))
        assert await _group_user(resolver, _group("mute", "/mute")) is None
        assert await _usage_today() == _DAILY_QUOTA
        assert await _ledger() == {"hello 0": False, "hello 1": False, "/quota": True, "/mute": True}
        fx.send_quota_exceeded_reply.assert_not_awaited()
