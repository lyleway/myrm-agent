"""One workspace scan at a time, off the event loop.

[INPUT]
- (none — stdlib only: asyncio, weakref, collections.abc)

[OUTPUT]
- run_scan: runs a blocking workspace scan on a worker thread, one scan at a time per event loop

[POS]
The shared concurrency boundary of the endpoints that read a workspace's file system for the GUI (``/browse``,
``/browse/files``, ``/browse/search``, ``/browse/content``, ``/suggest``). A scan is CPU-bound Python behind a few
system calls, so threads do not run it in parallel: they take the interpreter lock in turns, and a second concurrent
scan slows the first by more than it adds. The scans therefore take turns, and an agent that writes files at one per
second and so triggers a refresh each time cannot pile them up on the thread pool or keep the event loop from
answering anything else.
"""

from __future__ import annotations

import asyncio
import weakref
from collections.abc import Callable

# An asyncio primitive binds to the loop that first waits on it, so each loop gets its own semaphore.
_scan_slots: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = weakref.WeakKeyDictionary()


def _scan_slot() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    slot = _scan_slots.get(loop)
    if slot is None:
        slot = _scan_slots[loop] = asyncio.Semaphore(1)
    return slot


async def run_scan[**P, T](scan: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> T:
    """Run the blocking *scan* on a worker thread once the previous scan has finished.

    A caller cancelled while it waits for its turn never starts the scan and holds nothing. A caller cancelled while
    the scan runs stops waiting, but the thread cannot be stopped, so the turn is handed on only when the thread is
    done: the next scan never overlaps the one still running.
    """
    slot = _scan_slot()
    await slot.acquire()
    worker = asyncio.create_task(asyncio.to_thread(scan, *args, **kwargs))
    worker.add_done_callback(lambda _finished: slot.release())
    return await asyncio.shield(worker)
