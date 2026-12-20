"""A driver call that stays silent until the test answers it, to see whether the code under test cancels or waits on it.

[OUTPUT]
- SilentCall: a driver call nobody answers until `answer`, recording `started`, `cancelled` and `finished`

[POS]
Cancelling a patchright call waits for the driver's answer again, so code that cancels a call the driver does not
answer is held as long as the driver stays silent. The unit tests of the bounded waits need such a call to leave
unanswered, to answer late or to fail, and a record of whether the code under test cancelled it.
"""

from __future__ import annotations

import asyncio


class SilentCall:
    """A driver call nobody answers until ``answer`` is called; records whether its caller cancelled it."""

    def __init__(self) -> None:
        self._answered = asyncio.Event()
        self.started = asyncio.Event()
        self.cancelled = False
        self.finished = False
        self.failure: Exception | None = None

    async def call(self) -> None:
        self.started.set()
        try:
            await self._answered.wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        if self.failure is not None:
            raise self.failure
        self.finished = True

    def answer(self, *, failure: Exception | None = None) -> None:
        self.failure = failure
        self._answered.set()
