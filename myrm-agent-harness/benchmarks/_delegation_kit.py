"""Drive turns on the scripted agent: the pool, a turn and its record, a turn caught in flight.

[INPUT]
- api.delegation (POS: the public delegation surface, the only part of the harness used here)
- benchmarks/_delegation_stub_agent.py (POS: the scripted agent)

[OUTPUT]
- Turn: what one delegated turn streamed back, and how long it took
- pool: a pool with the scripted agent registered (declaring the session mode it asks in), closed on exit
- run_turn: run one turn; in_flight: start one and wait until its agent has announced its pid
- ended_within: the finished turn, or None when it hangs; history_of: the prompts a ``/history`` reply lists
- Allow, MemoryStore: a broker that allows at once, and a session store that outlives the pool

[POS]
Shared by ``bench_delegation.py`` (the timings) and ``_delegation_selftests.py`` (the reliability tests), so both drive
the host through the same public calls a host application makes.
"""

from __future__ import annotations

import asyncio
import sys
import time
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from myrm_agent_harness.api.delegation import (
    AcpError,
    ClientIdentity,
    CliSessionRecord,
    CliSessionStore,
    PermissionBroker,
    PermissionRequest,
    PermissionVerdict,
    RuntimeConfig,
    RuntimeEvent,
    RuntimeEventType,
    RuntimePool,
)

STUB = Path(__file__).resolve().with_name("_delegation_stub_agent.py")
AGENT = "stub"
# The session mode the scripted agent reports and asks in: it is no known agent, so its config declares the mode.
ASK_MODE = "default"
HOST = ClientIdentity(name="delegation-benchmark", title="Delegation benchmark", version="1.0.0")
PID_PREFIX = "[pid] "
# A turn that has not ended this long after the fault meant to end it counts as hung.
HUNG_SECONDS = 20.0


@dataclass(frozen=True, slots=True)
class Turn:
    """What one delegated turn streamed back, and how long it took."""

    events: tuple[RuntimeEvent, ...]
    first_text_s: float | None
    total_s: float

    @property
    def text(self) -> str:
        return "".join(str(e.data["content"]) for e in self.events if e.type is RuntimeEventType.TEXT_DELTA)

    @property
    def error(self) -> AcpError | None:
        for event in self.events:
            error = event.data.get("error")
            if event.type is RuntimeEventType.ERROR and isinstance(error, AcpError):
                return error
        return None

    @property
    def notices(self) -> list[str]:
        return [str(e.data["status"]) for e in self.events if e.type is RuntimeEventType.STATUS_UPDATE]

    @property
    def ended(self) -> bool:
        """The turn finished by itself: a ``done`` and no error."""
        return self.error is None and any(e.type is RuntimeEventType.DONE for e in self.events)


class Allow:
    """A broker that allows at once: the host's machine path, with no person in it."""

    async def decide(self, request: PermissionRequest) -> PermissionVerdict:
        return PermissionVerdict(allowed=True)


class MemoryStore(CliSessionStore):
    """The host's durable store, standing in as a dict that outlives the pool."""

    def __init__(self) -> None:
        self.records: dict[str, CliSessionRecord] = {}

    async def load(self, session_id: str) -> CliSessionRecord | None:
        return self.records.get(session_id)

    async def save(self, session_id: str, record: CliSessionRecord) -> None:
        self.records[session_id] = record


@asynccontextmanager
async def pool(
    *, store: CliSessionStore | None = None, state_file: Path | None = None, timeout: int = 60
) -> AsyncIterator[RuntimePool]:
    """A pool with the scripted agent registered; ``state_file`` lets a restarted agent give its sessions back."""
    runtime_pool = RuntimePool(cli_session_store=store)
    args = [str(STUB), *(["--state-file", str(state_file)] if state_file else [])]
    config = RuntimeConfig(
        backend_type="acp",
        command=sys.executable,
        args=args,
        timeout_seconds=timeout,
        client=HOST,
        ask_mode=ASK_MODE,
    )
    runtime_pool.register(AGENT, config)
    try:
        yield runtime_pool
    finally:
        await runtime_pool.close_all()


async def run_turn(
    runtime_pool: RuntimePool,
    prompt: str,
    *,
    workspace: Path,
    session: str = "bench",
    permissions: PermissionBroker | None = None,
    on_text: Callable[[str], None] | None = None,
) -> Turn:
    started = time.perf_counter()
    first: float | None = None
    events: list[RuntimeEvent] = []
    stream = runtime_pool.run_turn(AGENT, prompt, session, workspace=str(workspace), permissions=permissions)
    async with aclosing(stream):
        async for event in stream:
            events.append(event)
            if event.type is RuntimeEventType.TEXT_DELTA:
                first = time.perf_counter() - started if first is None else first
                if on_text is not None:
                    on_text(str(event.data["content"]))
    return Turn(tuple(events), first, time.perf_counter() - started)


async def in_flight(runtime_pool: RuntimePool, prompt: str, *, workspace: Path) -> tuple[asyncio.Task[Turn], int]:
    """Start a turn and wait until its agent has announced its pid, so the turn is demonstrably running."""
    announced: asyncio.Future[int] = asyncio.get_running_loop().create_future()

    def seen(text: str) -> None:
        if text.startswith(PID_PREFIX) and not announced.done():
            announced.set_result(int(text.removeprefix(PID_PREFIX)))

    turn = asyncio.create_task(run_turn(runtime_pool, prompt, workspace=workspace, on_text=seen))
    watched: set[asyncio.Future[int] | asyncio.Task[Turn]] = {announced, turn}
    await asyncio.wait(watched, timeout=HUNG_SECONDS, return_when=asyncio.FIRST_COMPLETED)
    if not announced.done():
        turn.cancel()
        await asyncio.gather(turn, return_exceptions=True)
        raise RuntimeError(f"the agent never announced itself for {prompt!r}")
    return turn, announced.result()


async def ended_within(turn: asyncio.Task[Turn], seconds: float = HUNG_SECONDS) -> Turn | None:
    """The finished turn, or None when it is still running after ``seconds`` (it is then cancelled)."""
    await asyncio.wait({turn}, timeout=seconds)
    if turn.done():
        return turn.result()
    turn.cancel()
    await asyncio.gather(turn, return_exceptions=True)
    return None


def history_of(reply: str) -> list[str]:
    """The prompts of the session as the scripted agent's ``/history`` reply lists them."""
    return reply.removeprefix("[history] ").split("|")
