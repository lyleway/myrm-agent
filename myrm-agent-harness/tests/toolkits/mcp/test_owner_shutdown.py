"""``OwnerShutdown`` cancels an owner task; with ``guard_teardown`` never while the SDK is tearing its transport down.

The real-process proof (a cancel landing inside the SDK's shielded stdio teardown hangs the owner and leaves the
server running) is ``test_session_actor_start_cancel_integration.py``, and the remote counterpart (a session end the
server never answers must not hold the close) is ``test_session_actor_remote_close.py``; these tests pin the contract
itself.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

import pytest

from myrm_agent_harness.toolkits.mcp.owner_shutdown import OwnerShutdown

if TYPE_CHECKING:
    from mcp.client._transport import TransportStreams

# A cancel that never lands must fail the test, not hang it.
_PATIENCE_S = 5.0


class _Transport:
    """A transport whose teardown waits until the test lets it finish."""

    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.tearing_down = asyncio.Event()
        self.finish = asyncio.Event()
        self.torn_down = False

    async def __aenter__(self) -> TransportStreams:
        self.entered.set()
        # OwnerShutdown hands the streams through untouched, so their content is irrelevant to these tests.
        return cast("TransportStreams", ("read", "write"))

    async def __aexit__(self, *exc_info: object) -> None:
        self.tearing_down.set()
        await self.finish.wait()
        self.torn_down = True


async def test_the_owner_is_cancelled_while_its_transport_is_in_use() -> None:
    shutdown, transport = OwnerShutdown(guard_teardown=True), _Transport()
    transport.finish.set()

    async def owner() -> None:
        async with shutdown.watch(transport):
            await asyncio.Event().wait()

    task = asyncio.create_task(owner())
    await transport.entered.wait()
    shutdown.cancel(task)

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=_PATIENCE_S)
    assert transport.torn_down


async def test_no_cancel_reaches_the_owner_while_the_transport_is_torn_down() -> None:
    shutdown, transport = OwnerShutdown(guard_teardown=True), _Transport()

    async def owner() -> None:
        async with shutdown.watch(transport):
            return

    task = asyncio.create_task(owner())
    await transport.tearing_down.wait()
    shutdown.cancel(task)
    await asyncio.sleep(0)  # a cancel sent now would land at the teardown's wait

    assert not task.done()
    transport.finish.set()
    await task  # ends by itself, not cancelled
    assert transport.torn_down


async def test_without_the_guard_the_owner_is_cancelled_while_the_transport_is_torn_down() -> None:
    shutdown, transport = OwnerShutdown(guard_teardown=False), _Transport()

    async def owner() -> None:
        async with shutdown.watch(transport):
            return

    task = asyncio.create_task(owner())
    await transport.tearing_down.wait()
    shutdown.cancel(task)

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=_PATIENCE_S)
    assert not transport.torn_down


@pytest.mark.parametrize("body_raises", [False, True], ids=["body ends", "body raises"])
async def test_the_owner_can_be_cancelled_again_once_the_transport_is_closed(body_raises: bool) -> None:
    shutdown, transport = OwnerShutdown(guard_teardown=True), _Transport()
    transport.finish.set()
    closed = asyncio.Event()

    async def owner() -> None:
        try:
            async with shutdown.watch(transport):
                if body_raises:
                    raise RuntimeError("the session broke")
        except RuntimeError:
            pass
        closed.set()
        await asyncio.Event().wait()  # the pause before the next attempt

    task = asyncio.create_task(owner())
    await closed.wait()
    shutdown.cancel(task)

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=_PATIENCE_S)


async def test_an_exception_of_the_body_reaches_the_owner_unchanged() -> None:
    shutdown, transport = OwnerShutdown(guard_teardown=True), _Transport()
    transport.finish.set()

    with pytest.raises(RuntimeError, match="the session broke"):
        async with shutdown.watch(transport):
            raise RuntimeError("the session broke")
    assert transport.torn_down
