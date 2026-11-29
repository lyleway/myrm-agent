"""One lock per chat for everything that changes its copies.

[INPUT]
- (none: leaf module)

[OUTPUT]
- chat_lock: an async context that serialises isolating, removing and tearing down the copies of one chat

[POS]
Isolating a chat creates directories, branches and rows over several seconds and then rewrites the chat's folders; two of
them at once (a double click, an isolate racing a removal) would each see the other half done. Different chats never wait
for each other, and a chat that is not being worked on holds no lock object.
"""

from __future__ import annotations

import asyncio
import contextlib
import weakref
from collections.abc import AsyncIterator

_LOCKS: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()


@contextlib.asynccontextmanager
async def chat_lock(chat_id: str) -> AsyncIterator[None]:
    lock = _LOCKS.get(chat_id)
    if lock is None:
        lock = _LOCKS[chat_id] = asyncio.Lock()
    async with lock:
        yield
