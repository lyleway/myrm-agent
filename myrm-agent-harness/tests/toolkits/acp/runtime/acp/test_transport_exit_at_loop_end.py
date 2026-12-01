"""A close still running when the event loop ends leaves the SDK's transport generators finished.

``asyncio.run`` cancels every task as it ends and then closes the async generators that are still open. A transport
exit it cancelled before the loop ran it never started, so the SDK's two nested generators (the agent process and the
stdio transport inside it) stayed open and were closed at once: the inner one failed with ``aclose(): asynchronous
generator is already running``. The scripted agent is the real SDK over a real process; only the loop's end is timed.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from tests.toolkits.acp.runtime.acp._fakes import make_pool, run_turn

if TYPE_CHECKING:
    from pathlib import Path


def test_a_close_in_flight_when_the_loop_ends_leaves_no_generator_open(tmp_path: Path) -> None:
    problems: list[str] = []
    close_unfinished: list[bool] = []

    async def end_the_loop_while_a_close_is_running() -> None:
        pool = make_pool()
        await run_turn(pool, [], workspace=tmp_path)
        closing = asyncio.create_task(pool.close_all())
        await asyncio.sleep(0)
        close_unfinished.append(not closing.done())

    with asyncio.Runner() as runner:
        runner.get_loop().set_exception_handler(lambda _loop, context: problems.append(str(context["message"])))
        runner.run(end_the_loop_while_a_close_is_running())

    assert close_unfinished == [True]
    assert problems == []
