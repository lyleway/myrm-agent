"""A paired member's daily quota holds on the real ledger, end to end through the DM resolver.

``PolicyResolver.resolve_dm_user`` runs on a file database with the production transaction policy and the real
``SqlPairingStore``; only the quota reply is a stub. The resolver writes each ledger row in a background task, so every
message waits for the writes its resolution started before the next message arrives: the quota counts rows that exist.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.channels.protocols.pairing import DmPolicy, PairingRole, PairingStatus
from app.channels.routing.policy_resolver import PolicyResolver
from app.channels.types import InboundMessage
from app.core.channel_bridge.pairing_store import SqlPairingStore
from app.database.connection import get_session
from app.database.repositories.channel_message_repo import ChannelMessageRepository
from tests.support.policy_sqlite import policy_database

_CHANNEL = "feishu"
_SENDER = "user123"
_MEMBER_USER_ID = f"paired_member_{_CHANNEL}_{_SENDER}"
_DAILY_QUOTA = 2


def _dm(message_id: str) -> InboundMessage:
    return InboundMessage(
        channel=_CHANNEL,
        sender_id=_SENDER,
        sender_name="Alice",
        content=f"hello {message_id}",
        chat_id=f"dm_{_SENDER}",
        message_id=message_id,
    )


async def _usage_today() -> int:
    async with get_session() as session:
        return await ChannelMessageRepository.get_daily_trigger_count(session, _CHANNEL, _SENDER)


async def _resolve_and_settle(resolver: PolicyResolver, msg: InboundMessage) -> str | None:
    """Resolve one DM, then wait for the ledger writes that this resolution started."""
    before = asyncio.all_tasks()
    user_id = await resolver.resolve_dm_user(msg)
    await asyncio.gather(*(asyncio.all_tasks() - before))
    return user_id


@pytest.mark.asyncio
async def test_member_is_turned_away_at_the_daily_quota_with_the_quota_reply(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with policy_database(tmp_path / "ledger.db", monkeypatch):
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

        for n in range(_DAILY_QUOTA):
            assert await _resolve_and_settle(resolver, _dm(f"m{n}")) == _MEMBER_USER_ID
        assert await _usage_today() == _DAILY_QUOTA

        assert await _resolve_and_settle(resolver, _dm("over-quota")) is None
        fx.send_quota_exceeded_reply.assert_awaited_once()
        assert await _usage_today() == _DAILY_QUOTA
