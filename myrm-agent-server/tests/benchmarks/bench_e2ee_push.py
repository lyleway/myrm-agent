"""What end-to-end encryption adds to a streamed event: the time before its bytes leave the app, the CPU it costs, its size.

Run from ``myrm-agent-server``; the output is JSON and nothing here gates on a timing:

    uv run python -m tests.benchmarks.bench_e2ee_push [--events 200] [--interval-ms 10] [--burst 1000]

One app, with the real ``E2EEMiddleware``, answers both modes; they differ only in whether the request carries a session
(``X-E2EE-Session`` after a real Noise handshake), so the comparison is a deployment that has E2EE switched on, with and
without a browser that uses it. For each event size:

- ``push_latency_ms``: a route emits one event every ``--interval-ms``; the time from the route handing the event over to
  its bytes leaving the app's ``send``. The stream is the shape of a model's output, so events never queue behind each other;
- ``burst``: ``--burst`` events emitted back to back; events per second, and the CPU microseconds one event costs (CPU time
  holds still when the machine is busy; wall time does not);
- ``wire_bytes_per_event``: what leaves the app per event, plain and sealed.

Every sealed stream is also opened with the browser's keys and must equal the events sent, and the marker every event
carries must be on the wire in the clear for the plain mode and nowhere on it for the sealed one: a figure for a stream
that did not arrive intact, or that leaked, is never printed.

What is not measured: the socket, the tunnel or relay, and the browser's own decryption (this client is Python).
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.metadata
import json
import math
import os
import platform
import statistics
import time
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass

from fastapi import FastAPI
from starlette.responses import StreamingResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.middleware.e2ee import E2EEMiddleware
from app.remote_access.e2ee import noise
from tests.support.e2ee_browser import E2EEBrowser

MARKER = "plaintext-marker-7f3a1c"
EVENT_SIZES = (128, 4096, 32768)
_MODES = ("plain", "e2ee")


def event_text(index: int, size: int) -> str:
    """One server-sent event of ``size`` bytes (more only when the size is below the frame of an event)."""
    head = f'data: {{"seq":{index},"note":"{MARKER}","pad":"'
    tail = '"}\n\n'
    return head + "x" * max(0, size - len(head) - len(tail)) + tail


class _Trace:
    """When the route handed each event over, and what left the app, when."""

    def __init__(self) -> None:
        self.emitted: list[float] = []
        self.left: list[float] = []
        self.wire: list[bytes] = []


def _app(trace: _Trace) -> ASGIApp:
    app = FastAPI()

    @app.get("/stream")
    async def _stream(count: int, size: int, interval_ms: float) -> StreamingResponse:
        async def parts() -> AsyncIterator[bytes]:
            for index in range(count):
                if interval_ms:
                    await asyncio.sleep(interval_ms / 1000)
                trace.emitted.append(time.perf_counter())
                yield event_text(index, size).encode()

        return StreamingResponse(parts(), media_type="text/event-stream")

    app.add_middleware(E2EEMiddleware)

    async def traced(scope: Scope, receive: Receive, send: Send) -> None:
        async def stamp(message: Message) -> None:
            if message["type"] == "http.response.body" and message.get("body"):
                trace.left.append(time.perf_counter())
                trace.wire.append(message["body"])
            await send(message)

        await app(scope, receive, stamp)

    return traced


async def _serve(app: ASGIApp, headers: list[tuple[str, str]], query: str) -> None:
    """One GET of ``/stream`` as a server delivers it: the body, then silence until the response is over."""
    finished = asyncio.Event()
    asked = False

    async def receive() -> Message:
        nonlocal asked
        if not asked:
            asked = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await finished.wait()
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        if message["type"] == "http.response.body" and not message.get("more_body", False):
            finished.set()

    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/stream",
        "raw_path": b"/stream",
        "query_string": query.encode(),
        "root_path": "",
        "headers": [(name.encode(), value.encode()) for name, value in headers],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
        "state": {},
    }
    await app(scope, receive, send)


def _summary(samples_ms: Sequence[float]) -> dict[str, float]:
    ordered = sorted(samples_ms)
    return {
        "n": len(ordered),
        "median_ms": round(statistics.median(ordered), 3),
        "p95_ms": round(ordered[max(math.ceil(0.95 * len(ordered)) - 1, 0)], 3),
        "max_ms": round(ordered[-1], 3),
    }


@dataclass(frozen=True, slots=True)
class _Run:
    """One stream as the app delivered it, and what serving it cost."""

    emitted: list[float]
    left: list[float]
    wire: list[bytes]
    cpu_s: float
    wall_s: float


class _Rig:
    """The app, one browser session, and the checks every stream has to pass."""

    def __init__(self, browser: E2EEBrowser) -> None:
        self.trace = _Trace()
        self.app = _app(self.trace)
        self.browser = browser
        self.plaintext_events = {mode: 0 for mode in _MODES}

    async def stream(self, mode: str, *, count: int, size: int, interval_ms: float) -> _Run:
        trace = self.trace
        trace.emitted, trace.left, trace.wire = [], [], []
        headers = [("x-e2ee-session", self.browser.session_id)] if mode == "e2ee" else []
        cpu_start, wall_start = time.process_time(), time.perf_counter()
        await _serve(self.app, headers, f"count={count}&size={size}&interval_ms={interval_ms}")
        cpu_s, wall_s = time.process_time() - cpu_start, time.perf_counter() - wall_start
        run = _Run(trace.emitted, trace.left, trace.wire, cpu_s, wall_s)
        self._check(mode, count, size, run)
        return run

    def _check(self, mode: str, count: int, size: int, run: _Run) -> None:
        if not len(run.emitted) == len(run.left) == len(run.wire) == count:
            msg = f"{mode}: {count} events were sent but {len(run.wire)} body messages left the app"
            raise RuntimeError(msg)
        self.plaintext_events[mode] += sum(MARKER.encode() in body for body in run.wire)
        if mode == "e2ee":
            opened = self.browser.open_events("GET", "/stream", b"".join(run.wire))
            if opened != [event_text(index, size) for index in range(count)]:
                msg = "The sealed stream does not open to the events that were sent"
                raise RuntimeError(msg)


async def _size_report(rig: _Rig, size: int, *, events: int, interval_ms: float, burst: int) -> dict[str, object]:
    latency: dict[str, dict[str, float]] = {}
    bursts: dict[str, dict[str, float]] = {}
    wire: dict[str, float] = {}
    for mode in _MODES:
        paced = await rig.stream(mode, count=events, size=size, interval_ms=interval_ms)
        latency[mode] = _summary([(left - emitted) * 1000 for emitted, left in zip(paced.emitted, paced.left, strict=True)])
        pushed = await rig.stream(mode, count=burst, size=size, interval_ms=0)
        bursts[mode] = {"events_per_s": round(burst / pushed.wall_s), "cpu_us_per_event": round(pushed.cpu_s / burst * 1e6, 1)}
        wire[mode] = round(sum(len(body) for body in pushed.wire) / burst, 1)
    return {
        "event_bytes": size,
        "push_latency_ms": latency,
        "added_median_ms": round(latency["e2ee"]["median_ms"] - latency["plain"]["median_ms"], 3),
        "burst": bursts,
        "added_cpu_us_per_event": round(bursts["e2ee"]["cpu_us_per_event"] - bursts["plain"]["cpu_us_per_event"], 1),
        "wire_bytes_per_event": wire,
        "wire_growth": round(wire["e2ee"] / wire["plain"], 3),
    }


def _aead_implementation() -> str:
    """The library whose ChaCha20-Poly1305 the frames are sealed with, read from the module that seals them."""
    package = noise.ChaCha20Poly1305.__module__.split(".")[0]
    return f"ChaCha20-Poly1305 by {package} {importlib.metadata.version(package)}"


def _load() -> float | None:
    return round(os.getloadavg()[0], 2) if hasattr(os, "getloadavg") else None


async def measure(
    *, events: int = 200, interval_ms: float = 10.0, burst: int = 1000, sizes: Sequence[int] = EVENT_SIZES
) -> dict[str, object]:
    rig = _Rig(await E2EEBrowser.connect())
    load_start = _load()
    reports = [await _size_report(rig, size, events=events, interval_ms=interval_ms, burst=burst) for size in sizes]
    return {
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpus": os.cpu_count(),
            "aead": _aead_implementation(),
            "load_average_start": load_start,
            "load_average_end": _load(),
        },
        "sizes": reports,
        "plaintext_events_on_the_wire": rig.plaintext_events,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--events", type=int, default=200, help="paced events per size and mode (default 200)")
    parser.add_argument("--interval-ms", type=float, default=10.0, help="gap between paced events (default 10)")
    parser.add_argument("--burst", type=int, default=1000, help="back-to-back events per size and mode (default 1000)")
    args = parser.parse_args()
    report = asyncio.run(measure(events=args.events, interval_ms=args.interval_ms, burst=args.burst))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
