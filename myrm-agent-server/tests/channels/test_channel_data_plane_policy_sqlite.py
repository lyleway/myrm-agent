"""Channel ledger writes on a file database that runs the production transaction policy.

The plain ``sqlite+aiosqlite`` engine behind ``async_db`` does not run the transaction policy, so a write the policy
breaks passes there. These cases write through ``ChannelDataPlaneService`` on ``policy_database`` and check what the
ledger holds afterwards.
"""

from __future__ import annotations

import logging
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import func, select

from app.channels.protocols.pairing import PairingRole, PairingStatus
from app.channels.routing.channel_data_plane import ChannelDataPlaneService
from app.channels.routing.policy_resolver_support import check_sender_daily_quota
from app.channels.types import InboundMessage
from app.database.connection import get_session
from app.database.models.channel_message import ChannelMessageModel
from app.database.repositories.channel_message_repo import ChannelMessageRepository
from tests.support.policy_sqlite import policy_database

_CHANNEL = "feishu"
_SENDER = "user123"
_DATA_PLANE_LOGGER = "app.channels.routing.channel_data_plane"


def _inbound(message_id: str) -> InboundMessage:
    return InboundMessage(
        channel=_CHANNEL,
        sender_id=_SENDER,
        sender_name="Alice",
        content=f"hello {message_id}",
        chat_id="chat_1",
        message_id=message_id,
    )


async def _ledger_rows() -> int:
    async with get_session() as session:
        return int(await session.scalar(select(func.count(ChannelMessageModel.id))) or 0)


async def _usage_today() -> int:
    async with get_session() as session:
        return await ChannelMessageRepository.get_daily_trigger_count(session, _CHANNEL, _SENDER)


def _data_plane_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == _DATA_PLANE_LOGGER and record.levelno >= logging.WARNING
    ]


@pytest.mark.asyncio
async def test_three_trigger_messages_land_and_count_toward_the_quota(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async with policy_database(tmp_path / "ledger.db", monkeypatch):
        for n in range(3):
            assert await ChannelDataPlaneService.record_inbound(_inbound(f"m{n}"), is_trigger=True) is not None

        assert _data_plane_warnings(caplog) == []
        assert await _ledger_rows() == 3
        assert await _usage_today() == 3

        pairing = MagicMock()
        pairing.get_pairing_detail = AsyncMock(return_value=(PairingStatus.ACTIVE, PairingRole.MEMBER, 3))
        assert await check_sender_daily_quota(pairing, _inbound("probe")) == (True, 3, 3)


@pytest.mark.asyncio
async def test_repeated_message_id_is_absorbed_without_a_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async with policy_database(tmp_path / "ledger.db", monkeypatch):
        assert await ChannelDataPlaneService.record_inbound(_inbound("dup"), is_trigger=True) is not None
        assert await ChannelDataPlaneService.record_inbound(_inbound("dup"), is_trigger=True) is not None

        assert _data_plane_warnings(caplog) == []
        assert await _ledger_rows() == 1


@pytest.mark.asyncio
async def test_outbound_reply_lands_as_one_row(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async with policy_database(tmp_path / "ledger.db", monkeypatch):
        assert await ChannelDataPlaneService.record_outbound(_CHANNEL, "chat_1", "Task completed.") is not None

        assert _data_plane_warnings(caplog) == []
        async with get_session() as session:
            rows = (await session.execute(select(ChannelMessageModel.content, ChannelMessageModel.is_self))).all()
        assert [(row.content, row.is_self) for row in rows] == [("Task completed.", True)]
