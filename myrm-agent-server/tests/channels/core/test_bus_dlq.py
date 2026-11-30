import asyncio
from unittest.mock import AsyncMock

import pytest
from myrm_agent_harness.infra.delivery.dead_letter import DeadLetterQueue

from app.channels.core.base import BaseChannel
from app.channels.core.bus import MessageBus
from app.channels.core.outbound_failure import METADATA_DLQ_REPLAYS
from app.channels.types import ChannelCapabilities, ChannelStatus, OutboundMessage


class DummyChannel(BaseChannel):
    name = "dummy"

    def __init__(self):
        super().__init__()
        self.capabilities = ChannelCapabilities()
        self.send_mock = AsyncMock()
        self._status = ChannelStatus.RUNNING

    async def send(self, msg: OutboundMessage) -> str | None:
        return await self.send_mock(msg)


@pytest.fixture
def message_bus(tmp_path):
    return MessageBus(dlq_dir=tmp_path / "dlq")


@pytest.fixture
def dummy_channel():
    return DummyChannel()


@pytest.mark.asyncio
async def test_message_bus_dlq_on_failure(message_bus, dummy_channel):
    message_bus.register_channel(dummy_channel)

    # Make send fail
    dummy_channel.send_mock.side_effect = Exception("Simulated send failure")

    msg = OutboundMessage(channel="dummy", recipient_id="user1", content="test message", user_id="user1")

    await message_bus.start()

    # Publish message, it should fail and go to DLQ
    await message_bus.publish_outbound(msg)

    # Wait a bit for dispatch loop to process
    await asyncio.sleep(0.1)

    # Check DLQ
    dlq_msgs = await message_bus.get_dlq_messages()
    assert len(dlq_msgs) == 1

    # Get the actual message object from DLQ
    dlq_msg = dlq_msgs[0]

    assert dlq_msg.channel == "dummy"
    assert dlq_msg.recipient == "user1"
    assert dlq_msg.content["content"] == "test message"
    assert dummy_channel.send_mock.call_count > 0

    await message_bus.stop()


@pytest.fixture
def on_permanent_failure():
    return AsyncMock()


@pytest.fixture
async def failing_bus(tmp_path, dummy_channel, on_permanent_failure):
    """A started bus whose only channel refuses every send, with every dead-letter replay due as soon as it is asked for."""
    dummy_channel.send_mock.side_effect = Exception("Simulated send failure")
    bus = MessageBus(dlq_dir=tmp_path / "dlq", on_permanent_failure=on_permanent_failure)
    bus.register_channel(dummy_channel)
    await bus.start()
    _dlq(bus).retry_intervals_ms = [0]
    yield bus
    await bus.stop()


def _dlq(bus: MessageBus) -> DeadLetterQueue:
    assert bus._dlq is not None
    return bus._dlq


async def _publish_and_settle(bus: MessageBus) -> None:
    """Publish one message and wait until its first delivery has failed."""
    await bus.publish_outbound(OutboundMessage(channel="dummy", recipient_id="user1", content="test message", user_id="user1"))
    assert await bus.drain_outbound(timeout=5.0)


async def _replay_due(bus: MessageBus) -> None:
    """Let the dead-letter queue re-send what is due, then wait until the bus has dispatched it."""
    await _dlq(bus)._process_failed_messages()
    assert await bus.drain_outbound(timeout=5.0)


def _replays_seen_by(channel: DummyChannel) -> list[object]:
    """The replay count each send attempt carried: None for the first send, then 1, 2, ..."""
    return [(call.args[0].metadata or {}).get(METADATA_DLQ_REPLAYS) for call in channel.send_mock.await_args_list]


@pytest.mark.asyncio
async def test_failed_replays_spend_the_retry_budget(failing_bus, dummy_channel, on_permanent_failure):
    """A replay that fails again counts, so a message no channel takes ends as a permanent failure, not an endless loop."""
    budget = _dlq(failing_bus).max_retries
    await _publish_and_settle(failing_bus)
    (failed,) = await failing_bus.get_dlq_messages()
    assert failed.retry_count == 0

    for replay in range(1, budget):
        await _replay_due(failing_bus)
        (failed,) = await failing_bus.get_dlq_messages()
        assert failed.retry_count == replay
    on_permanent_failure.assert_not_awaited()

    await _replay_due(failing_bus)
    (failed,) = await failing_bus.get_dlq_messages()
    assert failed.retry_count == budget
    on_permanent_failure.assert_awaited_once()

    assert _replays_seen_by(dummy_channel) == [None, *range(1, budget + 1)]
    await _replay_due(failing_bus)
    assert dummy_channel.send_mock.await_count == budget + 1
    on_permanent_failure.assert_awaited_once()


@pytest.mark.asyncio
async def test_replay_that_gets_through_ends_the_cycle(failing_bus, dummy_channel):
    dummy_channel.send_mock.side_effect = [Exception("Simulated send failure"), "msg_id_2"]
    await _publish_and_settle(failing_bus)
    assert len(await failing_bus.get_dlq_messages()) == 1

    await _replay_due(failing_bus)
    assert await failing_bus.get_dlq_messages() == []
    await _replay_due(failing_bus)
    assert dummy_channel.send_mock.await_count == 2


@pytest.mark.asyncio
async def test_manual_retry_of_a_permanent_failure_is_a_single_attempt(failing_bus, dummy_channel, on_permanent_failure):
    """Someone asked for one more try: it is made once, and a failure of it is reported, not replayed on a timer."""
    budget = _dlq(failing_bus).max_retries
    await _publish_and_settle(failing_bus)
    for _ in range(budget):
        await _replay_due(failing_bus)
    (failed,) = await failing_bus.get_dlq_messages()

    assert await failing_bus.retry_dlq_message(failed.id)
    assert await failing_bus.drain_outbound(timeout=5.0)
    (failed_again,) = await failing_bus.get_dlq_messages()
    assert failed_again.retry_count == budget
    assert on_permanent_failure.await_count == 2

    await _replay_due(failing_bus)
    assert dummy_channel.send_mock.await_count == budget + 2
