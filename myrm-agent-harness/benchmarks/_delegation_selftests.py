"""The five reliability self-tests of the delegation layer, after ADEMark's track C (C2 to C6).

ADEMark runs them against an app and a real model; here the agent is the scripted one, so a verdict says whether the
layer kept its promise at a moment the script chose, not how a particular agent behaves. Each test is pass or fail;
the figures beside the verdict say how it got there.

[INPUT]
- benchmarks/_delegation_kit.py (POS: drives turns on the scripted agent)
- api.delegation (POS: the public delegation surface)

[OUTPUT]
- SelfTest: one verdict, with the figures observed
- run_self_tests: the five verdicts; a test that cannot run is a failed verdict that carries the reason

[POS]
The reliability half of ``bench_delegation.py``. The only timing it judges is a hang: the bounds are far above what a
healthy host needs, so a busy machine does not turn a verdict red.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from _delegation_kit import MemoryStore, Turn, ended_within, history_of, in_flight, pool, run_turn

from myrm_agent_harness.api.delegation import AcpErrorCode

type Observed = dict[str, float | int | str | bool]

_KILL = getattr(signal, "SIGKILL", signal.SIGTERM)
# ADEMark's chat-lock test calls it a lock when the host does not answer for this long while an agent works.
_LOCK_SECONDS = 2.0
_WATCH_SECONDS = 0.01
# The turn limit of the long silence. The agent has to start inside it, so it stays well above a cold start.
_CUT_TIMEOUT_SECONDS = 8


@dataclass(frozen=True, slots=True)
class SelfTest:
    name: str
    passed: bool
    observed: Observed


async def _message_delivery(workspace: Path, state: Path) -> SelfTest:
    """C2: follow-ups sent while a turn runs reach the agent, once each and in the order they were sent."""
    expected = [f"follow-up {number}" for number in (1, 2, 3)]
    async with pool(state_file=state) as runtime_pool:
        holding, _ = await in_flight(runtime_pool, "/hold 1.2", workspace=workspace)
        followups: list[asyncio.Task[Turn]] = []
        for prompt in expected:
            await asyncio.sleep(0.2)
            followups.append(asyncio.create_task(run_turn(runtime_pool, prompt, workspace=workspace)))
        turns = [await holding, *await asyncio.gather(*followups)]
        history = history_of((await run_turn(runtime_pool, "/history", workspace=workspace)).text)
    delivered = [prompt for prompt in history if prompt.startswith("follow-up")]
    observed: Observed = {
        "sent": len(expected),
        "dropped": len(set(expected) - set(delivered)),
        "in_order": delivered == expected,
    }
    return SelfTest("message_delivery", delivered == expected and all(t.ended for t in turns), observed)


async def _loop_stall(workspace: Path, state: Path) -> SelfTest:
    """C3: the host's event loop keeps answering while an agent starts and streams."""
    longest = 0.0

    async def watch() -> None:
        nonlocal longest
        while True:
            before = time.perf_counter()
            await asyncio.sleep(_WATCH_SECONDS)
            longest = max(longest, time.perf_counter() - before - _WATCH_SECONDS)

    watcher = asyncio.create_task(watch())
    try:
        async with pool(state_file=state) as runtime_pool:
            turn = await run_turn(runtime_pool, "/hold 1", workspace=workspace)
    finally:
        watcher.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await watcher
    observed: Observed = {"longest_stall_ms": round(longest * 1000, 1), "events_streamed": turn.text.count("tick")}
    return SelfTest("loop_stall", turn.ended and longest < _LOCK_SECONDS, observed)


async def _agent_killed(workspace: Path, state: Path) -> SelfTest:
    """C4: when the agent process dies mid-turn the turn ends as a retryable crash, and the next turn gets the conversation."""
    async with pool(state_file=state) as runtime_pool:
        turn, pid = await in_flight(runtime_pool, "/hold 30", workspace=workspace)
        await asyncio.sleep(0.2)
        killed_at = time.perf_counter()
        os.kill(pid, _KILL)
        ended = await ended_within(turn)
        seconds = time.perf_counter() - killed_at
        next_turn = await run_turn(runtime_pool, "/history", workspace=workspace)
    error = ended.error if ended else None
    history_kept = "/hold 30" in history_of(next_turn.text)
    observed: Observed = {
        "error_code": error.code.value if error else "none",
        "retryable": error.retryable if error else False,
        "seconds_to_error": round(seconds, 2),
        "next_turn_ended": next_turn.ended,
        "history_kept": history_kept,
    }
    crashed = error is not None and error.code is AcpErrorCode.PROCESS_CRASHED and error.retryable
    return SelfTest("agent_killed", crashed and next_turn.ended and history_kept, observed)


async def _network_cut(workspace: Path, state: Path) -> SelfTest:
    """C5: a silence shorter than the turn limit is waited out; a longer one times out and the agent stays usable."""
    async with pool(state_file=state, timeout=30) as runtime_pool:
        mended = await run_turn(runtime_pool, "/silent 1.5", workspace=workspace)
    async with pool(state_file=state, timeout=_CUT_TIMEOUT_SECONDS) as runtime_pool:
        turn, _ = await in_flight(runtime_pool, "/silent 60", workspace=workspace)
        started = time.perf_counter()
        ended = await ended_within(turn)
        seconds = time.perf_counter() - started
        next_turn = await run_turn(runtime_pool, "ping", workspace=workspace, session="after the cut")
    error = ended.error if ended else None
    waited = mended.ended and "[recovered]" in mended.text
    timed_out = error is not None and error.code is AcpErrorCode.TIMEOUT
    observed: Observed = {
        "short_cut_waited_out": waited,
        "long_cut_error": error.code.value if error else "none",
        "seconds_to_timeout": round(seconds, 2),
        "next_turn_ended": next_turn.ended,
    }
    return SelfTest("network_cut", waited and timed_out and next_turn.ended, observed)


async def _host_restart(workspace: Path, state: Path) -> SelfTest:
    """C6: the host quits in the middle of a turn; a new host on the same store gets the conversation back."""
    store = MemoryStore()
    async with pool(store=store, state_file=state) as first:
        turn, _ = await in_flight(first, "/hold 30", workspace=workspace)
        await asyncio.sleep(0.2)
        turn.cancel()
        await asyncio.gather(turn, return_exceptions=True)
    async with pool(store=store, state_file=state) as second:
        resumed = await run_turn(second, "/history", workspace=workspace)
    history_kept = "/hold 30" in history_of(resumed.text)
    observed: Observed = {
        "resumed_turn_ended": resumed.ended,
        "history_kept": history_kept,
        "notices": ",".join(resumed.notices),
    }
    return SelfTest(
        "host_restart", resumed.ended and history_kept and "session_expired" not in resumed.notices, observed
    )


async def run_self_tests(workspace: Path) -> list[SelfTest]:
    tests = (_message_delivery, _loop_stall, _agent_killed, _network_cut, _host_restart)
    results: list[SelfTest] = []
    with tempfile.TemporaryDirectory(prefix="delegation-bench-") as state_dir:
        for number, test in enumerate(tests):
            try:
                results.append(await test(workspace, Path(state_dir) / f"agent-{number}.json"))
            except Exception as error:
                # A test that could not even run is a failed test with its reason, not a crash of the report.
                results.append(
                    SelfTest(test.__name__.removeprefix("_"), False, {"exception": f"{type(error).__name__}: {error}"})
                )
    return results
