"""An attachment hands a client the output it missed, then the output as it comes, and never holds the terminal up."""

from __future__ import annotations

import asyncio

import pytest

from app.services.terminal.attachment import Attachment
from tests.support.fake_terminal import settle


async def _collect(attachment: Attachment) -> list[bytes]:
    return [chunk async for chunk in attachment]


async def test_chunks_arrive_in_order_and_the_iteration_ends_with_the_exit_code() -> None:
    attachment = Attachment(b"before", limit=100)

    assert attachment.replay == b"before"
    assert attachment.offer(b"a")
    assert attachment.offer(b"b")
    attachment.end(3)

    assert await _collect(attachment) == [b"a", b"b"]
    assert attachment.exit_code == 3
    assert not attachment.dropped


async def test_the_iteration_waits_for_output_that_has_not_come_yet() -> None:
    attachment = Attachment(b"", limit=100)
    received = asyncio.ensure_future(anext(attachment))
    await settle()
    assert not received.done()

    attachment.offer(b"late")

    assert await asyncio.wait_for(received, timeout=2) == b"late"


async def test_what_was_queued_before_the_end_is_still_delivered() -> None:
    attachment = Attachment(b"", limit=100)
    attachment.offer(b"x")
    attachment.end(0)

    assert await anext(attachment) == b"x"
    with pytest.raises(StopAsyncIteration):
        await anext(attachment)


async def test_a_client_that_falls_behind_the_limit_is_dropped_and_its_queue_is_released() -> None:
    attachment = Attachment(b"", limit=10)

    assert attachment.offer(b"123456")
    assert not attachment.offer(b"789012")

    assert attachment.dropped
    assert await _collect(attachment) == []
    assert not attachment.offer(b"1")


async def test_a_chunk_that_exactly_fills_the_limit_is_accepted() -> None:
    attachment = Attachment(b"", limit=4)

    assert attachment.offer(b"1234")
    assert not attachment.dropped


async def test_collecting_chunks_frees_room_for_more() -> None:
    attachment = Attachment(b"", limit=4)
    assert attachment.offer(b"1234")
    assert await anext(attachment) == b"1234"

    assert attachment.offer(b"5678")
    assert not attachment.dropped


async def test_closing_finishes_at_once_and_wakes_a_waiting_reader() -> None:
    attachment = Attachment(b"", limit=100)
    attachment.offer(b"unread")
    waiting = Attachment(b"", limit=100)
    reader = asyncio.ensure_future(_collect(waiting))
    await settle()

    attachment.close()
    waiting.close()

    assert await _collect(attachment) == []
    assert await asyncio.wait_for(reader, timeout=2) == []
    assert attachment.exit_code is None
    assert not attachment.dropped


async def test_the_exit_code_of_an_attachment_that_was_closed_is_not_recorded() -> None:
    attachment = Attachment(b"", limit=100)
    attachment.close()

    attachment.end(9)

    assert attachment.exit_code is None
