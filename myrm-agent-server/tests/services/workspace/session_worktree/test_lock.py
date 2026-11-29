"""One change at a time per chat.

[INPUT]
- app.services.workspace.session_worktree.lock (POS: the lock under test)

[OUTPUT]
- Coverage that two changes of one chat never interleave, that different chats never wait for each other, that a failure
  inside releases the lock, and that a chat nobody works on keeps no lock object

[POS]
Isolating a chat makes directories, branches and rows over several steps; a second change in the middle of them (a double
click, a removal racing an isolate) would see the first one half done.
"""

from __future__ import annotations

import asyncio
import gc

import pytest

from app.services.workspace.session_worktree import lock
from app.services.workspace.session_worktree.lock import chat_lock


async def test_two_changes_of_one_chat_run_one_after_the_other() -> None:
    events: list[str] = []

    async def change(name: str) -> None:
        async with chat_lock("chat-one"):
            events.append(f"{name} starts")
            await asyncio.sleep(0.05)
            events.append(f"{name} ends")

    await asyncio.gather(change("first"), change("second"))

    assert events == ["first starts", "first ends", "second starts", "second ends"]


async def test_different_chats_do_not_wait_for_each_other() -> None:
    async with chat_lock("chat-one"):
        async with asyncio.timeout(1):
            async with chat_lock("chat-two"):
                pass


async def test_a_failure_inside_releases_the_lock() -> None:
    with pytest.raises(RuntimeError):
        async with chat_lock("chat-one"):
            raise RuntimeError("the change failed")

    async with asyncio.timeout(1):
        async with chat_lock("chat-one"):
            pass


async def test_a_chat_nobody_works_on_keeps_no_lock_object() -> None:
    async with chat_lock("chat-forgotten"):
        assert "chat-forgotten" in lock._LOCKS

    gc.collect()

    assert "chat-forgotten" not in lock._LOCKS
