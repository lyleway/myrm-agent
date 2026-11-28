"""The output buffer keeps a fast writer from filling memory and never loses a byte or the order of the chunks."""

from __future__ import annotations

import asyncio

import pytest

from myrm_agent_harness.toolkits.terminal.output_buffer import OutputBuffer


class _Reader:
    """Stands in for the pty reader: records whether the buffer asked it to pause or resume."""

    def __init__(self) -> None:
        self.events: list[str] = []

    def pause(self) -> None:
        self.events.append("pause")

    def resume(self) -> None:
        self.events.append("resume")


def _buffer(reader: _Reader, high_water: int = 10) -> OutputBuffer:
    return OutputBuffer(high_water=high_water, pause=reader.pause, resume=reader.resume)


async def test_chunks_come_out_in_the_order_they_went_in() -> None:
    buffer = _buffer(_Reader())
    buffer.feed(b"one")
    buffer.feed(b"two")

    assert [await buffer.read(), await buffer.read()] == [b"one", b"two"]


async def test_a_read_waits_for_the_next_chunk() -> None:
    buffer = _buffer(_Reader())
    pending = asyncio.ensure_future(buffer.read())
    await asyncio.sleep(0)
    assert not pending.done()

    buffer.feed(b"late")

    assert await pending == b"late"


async def test_the_end_of_the_output_comes_after_everything_queued() -> None:
    buffer = _buffer(_Reader())
    buffer.feed(b"tail")
    buffer.finish()

    assert [await buffer.read(), await buffer.read(), await buffer.read()] == [b"tail", b"", b""]


async def test_finish_wakes_a_reader_that_is_waiting() -> None:
    buffer = _buffer(_Reader())
    pending = asyncio.ensure_future(buffer.read())
    await asyncio.sleep(0)

    buffer.finish()

    assert await pending == b""


async def test_the_reader_is_paused_once_the_backlog_reaches_the_high_water_mark() -> None:
    reader = _Reader()
    buffer = _buffer(reader, high_water=10)

    buffer.feed(b"123456789")
    assert reader.events == []
    buffer.feed(b"0")
    assert reader.events == ["pause"]
    buffer.feed(b"more")
    assert reader.events == ["pause"], "the reader is paused once, however much arrives while it is paused"


async def test_the_reader_resumes_only_when_the_consumer_is_below_half_the_mark() -> None:
    reader = _Reader()
    buffer = _buffer(reader, high_water=10)
    buffer.feed(b"abcdef")
    buffer.feed(b"ghijkl")  # 12 bytes queued: paused
    assert reader.events == ["pause"]

    await buffer.read()  # 6 bytes left, above half of 10
    assert reader.events == ["pause"]
    await buffer.read()  # nothing left

    assert reader.events == ["pause", "resume"]


async def test_a_cancelled_read_leaves_the_buffer_usable() -> None:
    buffer = _buffer(_Reader())
    pending = asyncio.ensure_future(buffer.read())
    await asyncio.sleep(0)
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending

    buffer.feed(b"after")

    assert await buffer.read() == b"after"
