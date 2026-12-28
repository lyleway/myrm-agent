"""Unit tests for GroupContextBuffer's in-memory contract, with an empty ledger behind the read."""

from __future__ import annotations

import time
from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest

from app.channels.routing.channel_data_plane import ChannelDataPlaneService
from app.channels.routing.context_buffer import GroupContextBuffer
from app.channels.types import ContextEntry

_CHANNEL = "feishu"


@pytest.fixture(autouse=True)
def _no_ledger_rows() -> Iterator[None]:
    with patch.object(ChannelDataPlaneService, "get_recent_context_entries", new=AsyncMock(return_value=[])):
        yield


def _entry(sender: str = "user1", content: str = "hello") -> ContextEntry:
    return ContextEntry(sender_id=sender, content=content, timestamp=time.time())


class TestAppendAndDrain:
    async def test_drain_returns_appended_entries_oldest_first(self) -> None:
        buf = GroupContextBuffer()
        e1 = _entry("a", "msg1")
        e2 = _entry("b", "msg2")
        buf.append(_CHANNEL, "group1", e1)
        buf.append(_CHANNEL, "group1", e2)

        assert await buf.drain_async(_CHANNEL, "group1") == (e1, e2)

    async def test_drain_hands_each_message_out_once(self) -> None:
        buf = GroupContextBuffer()
        buf.append(_CHANNEL, "g", _entry())
        await buf.drain_async(_CHANNEL, "g")

        assert await buf.drain_async(_CHANNEL, "g") == ()

    async def test_drain_of_an_unknown_chat_is_empty(self) -> None:
        assert await GroupContextBuffer().drain_async(_CHANNEL, "nonexistent") == ()


class TestMaxEntries:
    async def test_oldest_evicted_when_full(self) -> None:
        buf = GroupContextBuffer(max_per_group=3)
        entries = [_entry("u", f"msg{i}") for i in range(5)]
        for e in entries:
            buf.append(_CHANNEL, "g", e)

        assert await buf.drain_async(_CHANNEL, "g") == (entries[2], entries[3], entries[4])


class TestTimeExpiry:
    async def test_expired_entries_are_not_handed_out(self) -> None:
        buf = GroupContextBuffer(max_age_seconds=60)
        old = ContextEntry(sender_id="u", content="old", timestamp=time.time() - 120)
        fresh = _entry("u", "fresh")
        buf.append(_CHANNEL, "g", old)
        buf.append(_CHANNEL, "g", fresh)

        assert await buf.drain_async(_CHANNEL, "g") == (fresh,)


class TestChatIsolation:
    async def test_different_chats_are_independent(self) -> None:
        buf = GroupContextBuffer()
        e1 = _entry("u", "group1_msg")
        e2 = _entry("u", "group2_msg")
        buf.append(_CHANNEL, "g1", e1)
        buf.append(_CHANNEL, "g2", e2)

        assert await buf.drain_async(_CHANNEL, "g1") == (e1,)
        assert await buf.drain_async(_CHANNEL, "g2") == (e2,)

    async def test_same_chat_id_in_two_channels_is_not_shared(self) -> None:
        buf = GroupContextBuffer()
        feishu = _entry("u", "from feishu")
        telegram = _entry("u", "from telegram")
        buf.append("feishu", "123", feishu)
        buf.append("telegram", "123", telegram)

        assert await buf.drain_async("feishu", "123") == (feishu,)
        assert await buf.drain_async("telegram", "123") == (telegram,)


class TestForget:
    async def test_forgetting_a_chat_leaves_the_others_untouched(self) -> None:
        buf = GroupContextBuffer()
        buf.append(_CHANNEL, "g1", _entry())
        buf.append(_CHANNEL, "g2", _entry())
        buf.forget(_CHANNEL, "g1")

        assert await buf.drain_async(_CHANNEL, "g1") == ()
        assert len(await buf.drain_async(_CHANNEL, "g2")) == 1

    async def test_forgetting_a_channel_leaves_other_channels_untouched(self) -> None:
        buf = GroupContextBuffer()
        buf.append("feishu", "g1", _entry())
        buf.append("feishu", "g2", _entry())
        kept = _entry("u", "telegram")
        buf.append("telegram", "g1", kept)
        buf.forget("feishu")

        assert await buf.drain_async("feishu", "g1") == ()
        assert await buf.drain_async("feishu", "g2") == ()
        assert await buf.drain_async("telegram", "g1") == (kept,)


class TestSweep:
    def test_chat_whose_messages_all_expired_is_released_without_being_drained(self) -> None:
        buf = GroupContextBuffer(max_age_seconds=60)
        buf.append(_CHANNEL, "abandoned", ContextEntry(sender_id="u", content="old", timestamp=time.time() - 120))

        assert (_CHANNEL, "abandoned") not in buf._store


class TestSenderName:
    async def test_sender_name_preserved_through_buffer(self) -> None:
        buf = GroupContextBuffer()
        e = ContextEntry(sender_id="u1", content="hi", timestamp=time.time(), sender_name="Alice")
        buf.append(_CHANNEL, "g", e)
        result = await buf.drain_async(_CHANNEL, "g")

        assert result == (e,)
        assert result[0].sender_name == "Alice"
